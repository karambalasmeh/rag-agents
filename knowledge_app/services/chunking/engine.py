"""
Chunking Engine  (Module 5 of the Knowledge Engine Service)
â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•

Responsibility
â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
Take NormalizedDocument objects from Module 3 (Normalization Engine) and
produce a flat list of DocumentChunk objects that are ready for embedding.

Algorithm per document
â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
1.  Routing: CONTENT â†’ semantic chunking; USE_CASE â†’ one chunk per UseCaseLink
2.  For CONTENT docs:
    a. Walk sections in order, maintaining a heading breadcrumb (h1/h2/h3 stack)
    b. Each heading section is flushed + emitted before starting a new slot
    c. Paragraph/list/table text is passed to SemanticSplitter
    d. Large sections that produce multiple semantic chunks each carry the
       correct breadcrumb from the heading that contained them
3.  Overlap is embedded in the chunk text by SemanticSplitter._stitch_overlap()
4.  All chunks are numbered 1-based, labelled with all four metadata layers,
    and total_chunks / is_first / is_last / position_ratio are set in a
    final post-processing pass
5.  Output: ChunkingResult (one per NormalizedDocument)

Chunk ID format
â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
    "<doc_id>_c<NNNN>"   e.g. "f28ee143_c0001"
    (1-based, zero-padded to 4 digits)

Retrieval neighbour lookup
â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
At retrieval time, given chunk "f28ee143_c0005", the retrieval engine can
immediately fetch "f28ee143_c0004" and "f28ee143_c0006" by ID from the
vector DB metadata store â€” no second vector search required.
"""

from __future__ import annotations

import json
import logging
import time
from datetime import datetime
from pathlib import Path
from typing import Iterator

from knowledge_app.core.config import settings
from knowledge_app.models.document import (
    ChunkingResult,
    DocumentChunk,
    DocumentSection,
    DocumentType,
    Language,
    MinistryChunkingResult,
    NormalizationResult,
    NormalizedDocument,
    SectionType,
    UseCaseLink,
)
from knowledge_app.services.chunking.splitters.semantic_splitter import SemanticSplitter

logger = logging.getLogger(__name__)

# Heading section types â€” these anchor the breadcrumb stack
_HEADING_TYPES = {SectionType.HEADING_1, SectionType.HEADING_2, SectionType.HEADING_3}
_HEADING_LEVEL = {
    SectionType.HEADING_1: 0,
    SectionType.HEADING_2: 1,
    SectionType.HEADING_3: 2,
}


class ChunkingEngine:
    """
    Module 5 entry point.

    Usage
    -----
    >>> from knowledge_app.services.chunking import ChunkingEngine
    >>> from knowledge_app.services.normalization import NormalizationEngine
    >>>
    >>> norm = NormalizationEngine()
    >>> result = norm.normalize_directory(Path("docs/Minsitries Data/ministry of health"))
    >>>
    >>> chunker = ChunkingEngine()
    >>> for doc in result.documents:
    ...     cr = chunker.chunk_document(doc)
    ...     print(f"{cr.total_chunks} chunks from {cr.document_title}")
    """

    def __init__(
        self,
        max_tokens: int | None = None,
        overlap_tokens: int | None = None,
        semantic_threshold: float | None = None,
        semantic_window: int | None = None,
        min_tokens: int | None = None,
    ) -> None:
        self._max_tokens = max_tokens or settings.chunk_max_tokens
        self._overlap_tokens = overlap_tokens or settings.chunk_overlap_tokens
        self._splitter = SemanticSplitter(
            threshold=semantic_threshold,
            window=semantic_window,
            min_tokens=min_tokens,
        )

    # â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•
    # Public API
    # â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•

    def chunk_document(self, doc: NormalizedDocument) -> ChunkingResult:
        """Chunk a single NormalizedDocument. Returns one ChunkingResult."""
        start = time.time()
        chunks: list[DocumentChunk] = []
        warnings: list[str] = []

        try:
            if doc.document_type == DocumentType.USE_CASE:
                chunks = self._chunk_use_case(doc)
            else:
                chunks = self._chunk_content(doc)
        except Exception as exc:
            msg = f"Chunking failed for {doc.doc_id}: {exc}"
            logger.exception(msg)
            warnings.append(msg)

        if not chunks:
            warnings.append("No chunks produced â€” document may be empty or too short.")

        # Final numbering pass
        chunks = self._finalise(chunks, doc)

        return ChunkingResult(
            doc_id=doc.doc_id,
            document_title=doc.title,
            ministry=doc.ministry,
            ministry_slug=doc.ministry_slug,
            document_type=doc.document_type,
            source_path=doc.source_path,
            total_chunks=len(chunks),
            chunks=chunks,
            warnings=warnings,
            duration_seconds=round(time.time() - start, 3),
        )

    def chunk_directory(self, norm_result: NormalizationResult) -> MinistryChunkingResult:
        """Chunk every NormalizedDocument in a NormalizationResult."""
        start = time.time()
        results: list[ChunkingResult] = []
        total_chunks = 0
        failed = 0
        errors: list[dict[str, str]] = []

        for doc in norm_result.documents:
            try:
                cr = self.chunk_document(doc)
                results.append(cr)
                total_chunks += cr.total_chunks
            except Exception as exc:
                failed += 1
                errors.append({"doc_id": doc.doc_id, "error": str(exc)})
                logger.error("chunk_directory: failed on %s: %s", doc.doc_id, exc)

        return MinistryChunkingResult(
            ministry=norm_result.ministry,
            total_documents=len(norm_result.documents),
            total_chunks=total_chunks,
            successful=len(results),
            failed=failed,
            results=results,
            errors=errors,
            duration_seconds=round(time.time() - start, 3),
        )

    # â”€â”€ Streaming generator (for SSE + UI progress) â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    def stream_directory(
        self,
        norm_result: NormalizationResult,
        output_dir: Path | None = None,
    ) -> Iterator[dict]:
        """
        Generator version of chunk_directory, yielding SSE-compatible dicts.

        Event types:
          {"type": "chunk_start",  "ministry": str, "total_docs": int}
          {"type": "chunk_file",   "doc_id": str, "title": str|None,
                                   "chunks": int, "status": "ok"|"error", "error": str|None,
                                   "saved_to": str|None}
          {"type": "chunk_done",   "total_chunks": int, "successful": int,
                                   "failed": int, "duration": float}
        """
        start = time.time()
        total_chunks = ok = failed = 0

        # Prepare output directory
        out_dir: Path | None = None
        if output_dir is not None:
            out_dir = Path(output_dir) / norm_result.ministry
            out_dir.mkdir(parents=True, exist_ok=True)

        yield {
            "type": "chunk_start",
            "ministry": norm_result.ministry,
            "total_docs": len(norm_result.documents),
        }

        for doc in norm_result.documents:
            try:
                cr = self.chunk_document(doc)
                total_chunks += cr.total_chunks
                ok += 1

                saved_path: str | None = None
                if out_dir is not None:
                    stem = Path(doc.source_path).stem
                    out_file = out_dir / f"{stem}_chunks.json"
                    out_file.write_text(
                        json.dumps(cr.model_dump(mode="json"), ensure_ascii=False, indent=2),
                        encoding="utf-8",
                    )
                    saved_path = str(out_file)

                yield {
                    "type": "chunk_file",
                    "doc_id": doc.doc_id,
                    "title": doc.title,
                    "chunks": cr.total_chunks,
                    "status": "ok",
                    "error": None,
                    "saved_to": saved_path,
                }
            except Exception as exc:
                failed += 1
                yield {
                    "type": "chunk_file",
                    "doc_id": doc.doc_id,
                    "title": doc.title,
                    "chunks": 0,
                    "status": "error",
                    "error": str(exc),
                    "saved_to": None,
                }

        yield {
            "type": "chunk_done",
            "total_chunks": total_chunks,
            "successful": ok,
            "failed": failed,
            "duration": round(time.time() - start, 3),
        }

    # â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•
    # CONTENT document chunking
    # â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•

    def _chunk_content(self, doc: NormalizedDocument) -> list[DocumentChunk]:
        """
        Walk sections maintaining a heading breadcrumb.
        Headings are prepended to the next content block; content sections
        are semantically split and each sub-chunk carries the correct breadcrumb.
        """
        chunks: list[DocumentChunk] = []
        breadcrumb: list[str] = []          # [h1_title, h2_title, h3_title]
        pending_heading_text: str = ""      # accumulated heading text to prepend
        pending_section_ids: list[str] = []
        pending_section_type = SectionType.PARAGRAPH

        for section in doc.sections:
            stype = section.section_type

            if stype in _HEADING_TYPES:
                # Headings update the breadcrumb and contribute their text
                # to the *next* content block rather than forming solo chunks
                level = _HEADING_LEVEL[stype]
                heading_title = (section.title or section.text or "").strip()

                # Trim breadcrumb back to this heading's level
                breadcrumb = breadcrumb[:level]
                breadcrumb.append(heading_title)

                pending_heading_text = (pending_heading_text + "\n" + heading_title).strip()
                pending_section_ids.append(section.section_id)
                pending_section_type = stype
                continue

            # Non-heading section: combine with any pending heading prefix
            body = section.text.strip()
            if not body:
                pending_section_ids.append(section.section_id)
                continue

            full_text = (pending_heading_text + "\n" + body).strip() if pending_heading_text else body
            section_ids = pending_section_ids + [section.section_id]
            pending_heading_text = ""
            pending_section_ids = []

            # Semantic split + overlap
            scored_slices = self._splitter.split_with_scores(
                full_text,
                max_tokens=self._max_tokens,
                overlap_tokens=self._overlap_tokens,
            )

            for slice_text, score in scored_slices:
                slice_text = slice_text.strip()
                if not slice_text:
                    continue
                chunks.append(
                    self._make_chunk(
                        doc=doc,
                        text=slice_text,
                        breadcrumb=list(breadcrumb),
                        section_ids=list(section_ids),
                        section_type=section.section_type,
                        semantic_score=score,
                    )
                )
                # Only first sub-chunk of a section carries all section_ids;
                # subsequent sub-chunks are continuations
                section_ids = [section.section_id]

        # Flush any trailing headings that had no body (edge case)
        if pending_heading_text and pending_section_ids:
            chunks.append(
                self._make_chunk(
                    doc=doc,
                    text=pending_heading_text,
                    breadcrumb=list(breadcrumb),
                    section_ids=list(pending_section_ids),
                    section_type=pending_section_type,
                    semantic_score=None,
                )
            )

        return chunks

    # â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•
    # USE_CASE document chunking
    # â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•

    def _chunk_use_case(self, doc: NormalizedDocument) -> list[DocumentChunk]:
        """
        One chunk per UseCaseLink so that each semantic unit â€” a PDF filename
        paired with its list of RAG use-cases â€” is embedded together.
        If there are no UseCaseLinks, fall back to content chunking.
        """
        if not doc.use_case_links:
            return self._chunk_content(doc)

        chunks: list[DocumentChunk] = []

        for link in doc.use_case_links:
            text = self._usecase_text(link)
            if not text.strip():
                continue
            chunks.append(
                self._make_chunk(
                    doc=doc,
                    text=text,
                    breadcrumb=[link.referenced_filename],
                    section_ids=[],
                    section_type=SectionType.USE_CASE_BLOCK,
                    semantic_score=None,
                )
            )

        return chunks

    @staticmethod
    def _usecase_text(link: UseCaseLink) -> str:
        """Render a UseCaseLink as clean text for embedding."""
        lines = []
        if link.referenced_filename:
            lines.append(f"Document: {link.referenced_filename}")
        if link.document_title_hint:
            lines.append(f"Title: {link.document_title_hint}")
        if link.use_cases:
            lines.append("Use Cases:")
            for uc in link.use_cases:
                lines.append(f"- {uc}")
        return "\n".join(lines)

    # â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•
    # Chunk construction helper
    # â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•

    def _make_chunk(
        self,
        *,
        doc: NormalizedDocument,
        text: str,
        breadcrumb: list[str],
        section_ids: list[str],
        section_type: SectionType,
        semantic_score: float | None,
    ) -> DocumentChunk:
        """Build a DocumentChunk with all metadata layers filled in."""
        token_count = self._splitter.count_tokens(text)

        # Detect overlap: overlap prefix ends at the first real newline
        overlap_prev = 0
        if "\n" in text:
            overlap_candidate = text.split("\n", 1)[0]
            overlap_prev = self._splitter.count_tokens(overlap_candidate)
            # Only count it as overlap if it's within the expected range
            if overlap_prev > self._overlap_tokens * 1.5:
                overlap_prev = 0  # probably a real heading, not overlap

        return DocumentChunk(
            # Identity (chunk_number, total_chunks, is_first, is_last set by _finalise)
            chunk_id="",          # placeholder â€” set in _finalise
            chunk_number=0,       # placeholder
            total_chunks=0,       # placeholder
            chunk_index=0,        # placeholder
            is_first=False,
            is_last=False,

            # Breadcrumb
            heading_breadcrumb=breadcrumb,
            primary_section_type=section_type,
            section_ids=section_ids,

            # Provenance
            doc_id=doc.doc_id,
            document_title=doc.title,
            source_path=doc.source_path,
            document_type=doc.document_type,
            ministry=doc.ministry,
            ministry_slug=doc.ministry_slug,
            language=doc.language,

            # Content
            text=text,
            token_count=token_count,
            char_count=len(text),

            # Quality
            position_ratio=0.0,   # set in _finalise
            overlap_tokens_prev=overlap_prev,
            overlap_tokens_next=0,
            semantic_score=semantic_score,

            chunked_at=datetime.utcnow(),
        )

    # â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•
    # Final numbering + metadata pass
    # â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•

    def _finalise(
        self,
        chunks: list[DocumentChunk],
        doc: NormalizedDocument,
    ) -> list[DocumentChunk]:
        """
        Assign chunk_id, chunk_number, chunk_index, total_chunks,
        position_ratio, is_first, is_last, overlap_tokens_next,
        and section_label (hierarchical H1-based numbering).
        """
        total = len(chunks)
        h1_index: int = 0
        prev_h1: str | None = None
        chunk_in_section: int = 0

        for i, chunk in enumerate(chunks):
            n = i + 1  # 1-based
            chunk.chunk_id = f"{doc.doc_id}_c{n:04d}"
            chunk.chunk_number = n
            chunk.chunk_index = i
            chunk.total_chunks = total
            chunk.is_first = i == 0
            chunk.is_last = i == total - 1
            chunk.position_ratio = round(i / max(total - 1, 1), 4)

            # overlap_tokens_next = the overlap_tokens_prev of the next chunk
            if i < total - 1:
                chunk.overlap_tokens_next = chunks[i + 1].overlap_tokens_prev

            # â”€â”€ Hierarchical section label â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
            # Use the first (H1) entry of the breadcrumb as the section key.
            # Preamble chunks (no heading yet) stay in section 0.
            current_h1: str | None = chunk.heading_breadcrumb[0] if chunk.heading_breadcrumb else None
            if current_h1 != prev_h1:
                if current_h1 is not None:
                    h1_index += 1   # new real section
                # else: still preamble â€” h1_index stays 0
                chunk_in_section = 0
                prev_h1 = current_h1
            chunk_in_section += 1
            chunk.section_label = f"{h1_index}.{chunk_in_section}"

        return chunks

