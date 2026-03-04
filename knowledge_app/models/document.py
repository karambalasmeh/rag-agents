"""
Pydantic data models for the Knowledge Engine pipeline.
Represents every state a document passes through:
  raw → normalized (M3) → chunked (M5) → embedded (M6)
"""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field


# ---------------------------------------------------------------------------
# Enumerations
# ---------------------------------------------------------------------------


class DocumentType(str, Enum):
    """
    CONTENT   – an actual ministry document (PDF / DOCX).
    USE_CASE  – a human-authored TXT file that describes why the documents
                in the same folder are valuable and what RAG use-cases they
                support.  These are treated as enrichment metadata and are
                linked back to the content documents they reference.
    """

    CONTENT = "content"
    USE_CASE = "use_case"


class FileFormat(str, Enum):
    PDF = "pdf"
    DOCX = "docx"
    TXT = "txt"
    UNKNOWN = "unknown"


class Language(str, Enum):
    ARABIC = "ar"
    ENGLISH = "en"
    MIXED = "mixed"
    UNKNOWN = "unknown"


class SectionType(str, Enum):
    HEADING_1 = "h1"
    HEADING_2 = "h2"
    HEADING_3 = "h3"
    PARAGRAPH = "paragraph"
    LIST_ITEM = "list_item"
    TABLE = "table"
    USE_CASE_BLOCK = "use_case_block"   # specific to USE_CASE documents
    DOCUMENT_REFERENCE = "doc_ref"      # a line that names a PDF inside a use-case file


# ---------------------------------------------------------------------------
# Sub-models
# ---------------------------------------------------------------------------


class DocumentSection(BaseModel):
    """A discrete, labelled chunk of text produced by the structure detector."""

    section_id: str = Field(description="Stable identifier: '<doc_id>_s<N>'")
    section_type: SectionType
    title: str | None = None           # heading text if this is a heading section
    text: str                          # cleaned body text
    level: int = 0                     # heading depth (0 = paragraph)
    order: int                         # position in document
    language: Language = Language.UNKNOWN
    referenced_files: list[str] = Field(
        default_factory=list,
        description="PDF/DOCX filenames mentioned in this section (use-case docs).",
    )
    metadata: dict[str, Any] = Field(default_factory=dict)


class UseCaseLink(BaseModel):
    """
    Extracted from a USE_CASE document: maps a PDF filename to its use-cases.
    This gets stored alongside content docs so the retrieval engine can surface
    *why* a document is relevant to an agent's task.
    """

    referenced_filename: str          # e.g. "0003_دليل_الخدمات_2023__1_.pdf"
    document_title_hint: str | None = None   # human-readable title found in text
    use_cases: list[str] = Field(default_factory=list)   # bullet-point use-cases
    raw_block: str = ""               # the original text block for audit purposes


# ---------------------------------------------------------------------------
# Core: RawDocument
# ---------------------------------------------------------------------------


class RawDocument(BaseModel):
    """
    What we get immediately after the file loader extracts text.
    No cleaning has been applied yet.
    """

    source_path: str
    file_format: FileFormat
    document_type: DocumentType
    ministry: str                     # folder-derived, e.g. "ministry of health"
    raw_text: str
    page_count: int | None = None
    extraction_errors: list[str] = Field(default_factory=list)
    extracted_at: datetime = Field(default_factory=datetime.utcnow)


# ---------------------------------------------------------------------------
# Core: NormalizedDocument  (output of Normalization Engine)
# ---------------------------------------------------------------------------


class NormalizedDocument(BaseModel):
    """
    The fully cleaned, structured document that is handed to the Chunking Engine.
    This is the primary output of Module 3.
    """

    # Identity
    doc_id: str = Field(description="SHA-256 of source_path (hex[:16])")
    source_path: str
    file_format: FileFormat
    document_type: DocumentType
    ministry: str
    ministry_slug: str                # snake_case, safe for metadata filters

    # Content
    language: Language
    title: str | None = None         # extracted or inferred document title
    sections: list[DocumentSection] = Field(default_factory=list)
    full_clean_text: str             # flat cleaned text (convenience for hashing)

    # USE_CASE enrichment  (populated only when document_type == USE_CASE)
    use_case_links: list[UseCaseLink] = Field(default_factory=list)

    # Provenance & quality
    original_char_count: int = 0
    clean_char_count: int = 0
    noise_ratio: float = 0.0         # (original - clean) / original
    normalization_warnings: list[str] = Field(default_factory=list)

    # Timestamps
    normalized_at: datetime = Field(default_factory=datetime.utcnow)

    # Passthrough for downstream engines
    extra_metadata: dict[str, Any] = Field(default_factory=dict)


# ---------------------------------------------------------------------------
# Pipeline result wrapper
# ---------------------------------------------------------------------------


class NormalizationResult(BaseModel):
    """Returned by NormalizationEngine.normalize_directory()"""

    ministry: str
    total_files: int
    successful: int
    failed: int
    documents: list[NormalizedDocument] = Field(default_factory=list)
    errors: list[dict[str, str]] = Field(default_factory=list)
    duration_seconds: float = 0.0


# ---------------------------------------------------------------------------
# Module 5 — Chunking Engine
# ---------------------------------------------------------------------------


class DocumentChunk(BaseModel):
    """
    A single semantic chunk produced by the Chunking Engine (Module 5).

    Chunks are numbered 1-based within their parent document so that the
    Retrieval Engine can fetch the immediate neighbours (chunk_number ± 1)
    by ID without a second vector search.

    Label layers
    ────────────
    1. Identity     – chunk_id, chunk_number, total_chunks, is_first, is_last
    2. Breadcrumb   – heading_breadcrumb (h1 → h2 → h3 path inside the doc)
    3. Provenance   – doc_id, document_title, ministry, ministry_slug, language
    4. Quality      – token_count, position_ratio, overlap tokens, semantic_score
    """

    # ── Layer 1: Identity ────────────────────────────────────────────────
    chunk_id: str = Field(
        description="'<doc_id>_c<NNNN>' — e.g. f28ee143_c0005"
    )
    chunk_number: int = Field(description="1-based sequential number within the document")
    total_chunks: int = Field(description="Total chunks in the parent document")
    is_first: bool = False
    is_last: bool = False
    section_label: str = Field(
        default="",
        description=(
            "Hierarchical position label: '{h1_index}.{chunk_within_section}'. "
            "'0.x' = preamble before any heading; '3.2' = 2nd chunk inside the 3rd H1 section."
        ),
    )

    # ── Layer 2: Breadcrumb ──────────────────────────────────────────────
    heading_breadcrumb: list[str] = Field(
        default_factory=list,
        description="Ordered list of heading titles from h1 → h2 → h3 at the point of this chunk",
    )
    primary_section_type: SectionType = SectionType.PARAGRAPH
    section_ids: list[str] = Field(
        default_factory=list,
        description="IDs of the M3 DocumentSection(s) this chunk was built from",
    )

    # ── Layer 3: Provenance ──────────────────────────────────────────────
    doc_id: str
    document_title: str | None = None
    source_path: str
    document_type: DocumentType
    ministry: str
    ministry_slug: str
    language: Language

    # ── Chunk content ────────────────────────────────────────────────────
    text: str                           # the actual chunk text (may include overlap prefix)
    token_count: int = 0
    char_count: int = 0
    chunk_index: int = Field(description="0-based index within the document")

    # ── Layer 4: Quality / retrieval signals ─────────────────────────────
    position_ratio: float = Field(
        default=0.0,
        description="Where in the doc this chunk sits: 0.0 = start, 1.0 = end",
    )
    overlap_tokens_prev: int = Field(
        default=0,
        description="How many tokens were prepended from the end of the previous chunk",
    )
    overlap_tokens_next: int = Field(
        default=0,
        description="How many tokens were appended from the start of the next chunk (set after stitching)",
    )
    semantic_score: float | None = Field(
        default=None,
        description="Cosine similarity drop that triggered the split before this chunk (lower = sharper topic shift)",
    )

    # ── Timestamp ────────────────────────────────────────────────────────
    chunked_at: datetime = Field(default_factory=datetime.utcnow)


class ChunkingResult(BaseModel):
    """Returned by ChunkingEngine.chunk_document() — one per NormalizedDocument."""

    doc_id: str
    document_title: str | None = None
    ministry: str
    ministry_slug: str
    document_type: DocumentType
    source_path: str
    total_chunks: int = 0
    chunks: list[DocumentChunk] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    duration_seconds: float = 0.0


class MinistryChunkingResult(BaseModel):
    """Returned by ChunkingEngine.chunk_directory() — one per ministry folder."""

    ministry: str
    total_documents: int = 0
    total_chunks: int = 0
    successful: int = 0
    failed: int = 0
    results: list[ChunkingResult] = Field(default_factory=list)
    errors: list[dict[str, str]] = Field(default_factory=list)
    duration_seconds: float = 0.0


# ---------------------------------------------------------------------------
# Module 4 — Versioning Engine
# ---------------------------------------------------------------------------


class VersionStatus(str, Enum):
    NEW = "new"
    CHANGED = "changed"
    UNCHANGED = "unchanged"


class VersionRecord(BaseModel):
    """One Firestore document per (doc_id, version_number) pair."""

    doc_id: str = Field(description="SHA-256[:16] of source_path")
    source_path: str = Field(description="Portable path: ministry/filename")
    ministry: str
    ministry_slug: str
    content_hash: str = Field(description="SHA-256 of full_clean_text")
    version_number: int = Field(default=1, description="Monotonically increasing per doc_id")
    status: VersionStatus
    normalized_at: datetime = Field(default_factory=datetime.utcnow)
    previous_content_hash: str | None = None
    previous_version_number: int | None = None


# ---------------------------------------------------------------------------
# Module 6 — Embedding Engine
# ---------------------------------------------------------------------------


class EmbeddingStatus(str, Enum):
    INDEXED   = "indexed"    # successfully embedded + stored in Firestore
    SKIPPED   = "skipped"    # vector already exists and chunk is unchanged
    FAILED    = "failed"     # embedding or upsert raised an exception


class ChunkEmbeddingResult(BaseModel):
    """Result for a single chunk."""
    chunk_id: str
    status: EmbeddingStatus
    error: str | None = None


class DocumentEmbeddingResult(BaseModel):
    """Result for all chunks from one source document."""
    doc_id: str
    source_path: str
    ministry_slug: str
    total_chunks: int = 0
    indexed: int = 0
    skipped: int = 0
    failed: int = 0
    chunk_results: list[ChunkEmbeddingResult] = Field(default_factory=list)
    duration_seconds: float = 0.0
    warnings: list[str] = Field(default_factory=list)


class MinistryEmbeddingResult(BaseModel):
    """Result for all documents in one ministry folder."""
    ministry: str
    total_documents: int = 0
    total_chunks: int = 0
    indexed: int = 0
    skipped: int = 0
    failed: int = 0
    results: list[DocumentEmbeddingResult] = Field(default_factory=list)
    errors: list[dict[str, str]] = Field(default_factory=list)
    duration_seconds: float = 0.0


# ── M7 Search ─────────────────────────────────────────────────────────────────

class SearchQuery(BaseModel):
    """Input parameters for a semantic search request."""
    query: str
    ministry_slug: str | None = None
    language: str | None = None
    document_type: str | None = None
    top_k: int = 10
    include_context: bool = True


class ChunkSearchResult(BaseModel):
    """A single ranked result returned by the search engine."""
    rank: int
    score: float                              # cosine similarity 0–1 (higher = better)
    chunk_id: str
    doc_id: str
    document_title: str | None = None
    source_path: str
    ministry: str
    ministry_slug: str
    language: str
    document_type: str
    text: str
    section_label: str = ""
    heading_breadcrumb: list[str] = Field(default_factory=list)
    chunk_number: int = 0
    total_chunks: int = 0
    token_count: int = 0
    context_prev: str | None = None           # text of chunk N-1
    context_next: str | None = None           # text of chunk N+1


class SearchResponse(BaseModel):
    """Full response from a semantic search query."""
    query: str
    top_k: int
    total_found: int = 0
    results: list[ChunkSearchResult] = Field(default_factory=list)
    duration_seconds: float = 0.0
    warnings: list[str] = Field(default_factory=list)
