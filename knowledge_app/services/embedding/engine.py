"""
Embedding Engine  (Module 6 of the Knowledge Engine Service)
â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•
Reads pre-chunked JSON files (output of Module 5)
  â†’ embeds each chunk's text with Vertex AI textembedding-gecko-multilingual
  â†’ upserts the chunk + its 3072-dim vector into Firestore (knowledge_chunks)
  â†’ Firestore native find_nearest() enables semantic search (Module 7)

Firestore document structure  (collection: knowledge_chunks)
â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
knowledge_chunks/<chunk_id>
  chunk_id, chunk_number, total_chunks, is_first, is_last
  section_label, heading_breadcrumb, primary_section_type
  doc_id, document_title, source_path, document_type
  ministry, ministry_slug, language
  text, token_count, char_count, position_ratio
  overlap_tokens_prev, overlap_tokens_next, semantic_score
  embedding: Vector([...768 floats...])   â† queryable via find_nearest()
  indexed_at: ISO timestamp

Skip logic
â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
A chunk is SKIPPED if a document already exists in Firestore with the
same chunk_id.  Run with force=True to re-embed everything.

Graceful degradation
â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
If Vertex AI or Firestore is unavailable the engine logs a warning and
returns FAILED results â€” no crash.
"""

from __future__ import annotations

import json
import logging
import time
from datetime import datetime
from pathlib import Path
from typing import Generator

from knowledge_app.core.config import settings
from knowledge_app.models.document import (
    ChunkEmbeddingResult,
    DocumentEmbeddingResult,
    EmbeddingStatus,
    MinistryEmbeddingResult,
)

logger = logging.getLogger(__name__)

# Embedding dimension â€” must be â‰¤ 2048 (Firestore Vector Search hard limit).
# gemini-embedding-001 supports Matryoshka truncation; 768 is requested explicitly.
_EMBEDDING_DIM = 768


def _init_vertex() -> "object | None":
    """Initialise google-genai client (AI Studio key or Vertex AI).  Returns client or None."""
    try:
        from google import genai
        from google.oauth2 import service_account

        if settings.google_api_key:
            # Free-tier Google AI Studio â€” no billing required
            # Embedding models (text-embedding-004, etc.) are only available
            # under the v1beta endpoint on generativelanguage.googleapis.com
            client = genai.Client(
                api_key=settings.google_api_key,
                http_options={"api_version": "v1beta"},
            )
            logger.info(
                "[M6] Google AI Studio initialised â€” model=%s",
                settings.vertex_embedding_model,
            )
        else:
            # Vertex AI â€” requires billing to be enabled on the GCP project
            creds = None
            if settings.google_credentials_path:
                creds = service_account.Credentials.from_service_account_file(
                    settings.google_credentials_path
                ).with_scopes(["https://www.googleapis.com/auth/cloud-platform"])
            client = genai.Client(
                vertexai=True,
                project=settings.google_project_id,
                location=settings.google_location,
                credentials=creds,
            )
            logger.info(
                "[M6] Vertex AI initialised â€” model=%s  project=%s",
                settings.vertex_embedding_model,
                settings.google_project_id,
            )
        return client
    except Exception as exc:  # noqa: BLE001
        logger.warning("[M6] Embedding client failed to initialise (%s).", exc)
        return None


def _init_firestore() -> "object | None":
    """Return a Firestore client or None."""
    try:
        from google.cloud import firestore

        if settings.google_credentials_path:
            from google.oauth2 import service_account
            creds = service_account.Credentials.from_service_account_file(
                settings.google_credentials_path
            )
            db = firestore.Client(project=settings.google_project_id, credentials=creds)
        else:
            db = firestore.Client(project=settings.google_project_id)
        logger.info("[M6] Firestore client initialised â€” collection=%s", settings.firestore_chunks_collection)
        return db
    except Exception as exc:  # noqa: BLE001
        logger.warning("[M6] Firestore client failed (%s).", exc)
        return None


class EmbeddingEngine:
    """
    Module 6 â€” embed DocumentChunks with Vertex AI and index into Firestore.

    Usage
    -----
    engine = EmbeddingEngine()

    # Embed one ministry
    result = engine.index_ministry("ministry of health")

    # Embed all ministries
    results = engine.index_all()

    # Stream progress events (used by SSE endpoint)
    for event in engine.stream_ministry("ministry of health"):
        yield event
    """

    def __init__(self) -> None:
        self._model = _init_vertex()
        self._db = _init_firestore()
        self._online = self._model is not None and self._db is not None

    # â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
    # Embedding
    # â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    def _embed_batch(self, texts: list[str]) -> list[list[float]]:
        """
        Embed a batch of texts via google-genai SDK (Google AI Studio).
        Returns a list of float vectors (dim=768), one per input text.
        Retries up to 6 times on 429 rate-limit, honouring the retryDelay
        supplied by the API.  Raises immediately on any other error.
        """
        import re as _re

        from google.genai import types

        max_retries = 6
        for attempt in range(max_retries):
            try:
                response = self._model.models.embed_content(
                    model=settings.vertex_embedding_model,
                    contents=texts,
                    config=types.EmbedContentConfig(
                        task_type="RETRIEVAL_DOCUMENT",
                        output_dimensionality=_EMBEDDING_DIM,
                    ),
                )
                return [list(e.values) for e in response.embeddings]
            except Exception as exc:
                msg = str(exc)
                if "429" in msg or "RESOURCE_EXHAUSTED" in msg:
                    # API provides the exact delay, e.g. "retryDelay": "14s"
                    m = _re.search(r"[Rr]etry.*?(\d+(?:\.\d+)?)\s*s", msg)
                    delay = float(m.group(1)) + 2.0 if m else (2 ** attempt) * 5.0
                    logger.warning(
                        "[M6] Rate limited (429) â€” sleeping %.1fs then retrying "
                        "(attempt %d/%d).",
                        delay, attempt + 1, max_retries,
                    )
                    time.sleep(delay)
                else:
                    raise  # hard error â€” propagate immediately
        raise RuntimeError(
            f"Embedding failed after {max_retries} retries due to persistent 429 rate-limiting."
        )

    # â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
    # Firestore helpers
    # â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    def _chunk_exists(self, chunk_id: str) -> bool:
        """True if the chunk has already been indexed."""
        try:
            ref = self._db.collection(settings.firestore_chunks_collection).document(chunk_id)
            return ref.get().exists
        except Exception:  # noqa: BLE001
            return False

    def _upsert_chunk(self, chunk: dict, embedding: list[float]) -> None:
        """Write chunk metadata + embedding vector to Firestore."""
        from google.cloud.firestore_v1.vector import Vector

        # Keep all metadata fields but exclude heavy/redundant ones
        payload = {k: v for k, v in chunk.items() if k not in ("section_ids",)}
        payload["embedding"] = Vector(embedding)
        payload["indexed_at"] = datetime.utcnow().isoformat()

        self._db.collection(settings.firestore_chunks_collection).document(
            chunk["chunk_id"]
        ).set(payload)

    # â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
    # Core indexing
    # â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    def index_document(
        self,
        chunk_file: Path,
        force: bool = False,
    ) -> DocumentEmbeddingResult:
        """
        Embed and index all chunks from one *_chunks.json file.

        Parameters
        ----------
        chunk_file : Path
            Absolute path to a *_chunks.json file produced by M5.
        force : bool
            If True, re-embed chunks that already exist in Firestore.
        """
        t0 = time.perf_counter()

        data = json.loads(chunk_file.read_text(encoding="utf-8"))
        chunks: list[dict] = data.get("chunks", [])
        doc_id: str = data.get("doc_id", chunk_file.stem)
        source_path: str = data.get("source_path", str(chunk_file))
        ministry_slug: str = data.get("ministry_slug", "")

        result = DocumentEmbeddingResult(
            doc_id=doc_id,
            source_path=source_path,
            ministry_slug=ministry_slug,
            total_chunks=len(chunks),
        )

        if not self._online:
            result.warnings.append("Embedding engine offline â€” Vertex AI or Firestore unavailable")
            result.failed = len(chunks)
            result.chunk_results = [
                ChunkEmbeddingResult(chunk_id=c.get("chunk_id", "?"), status=EmbeddingStatus.FAILED, error="engine offline")
                for c in chunks
            ]
            return result

        batch_size = settings.vertex_embedding_batch_size
        i = 0
        while i < len(chunks):
            batch = chunks[i : i + batch_size]

            # Determine which chunks in this batch need embedding
            to_embed: list[dict] = []
            to_skip: list[dict] = []
            for c in batch:
                if not force and self._chunk_exists(c["chunk_id"]):
                    to_skip.append(c)
                else:
                    to_embed.append(c)

            # Record skips
            for c in to_skip:
                result.chunk_results.append(
                    ChunkEmbeddingResult(chunk_id=c["chunk_id"], status=EmbeddingStatus.SKIPPED)
                )
                result.skipped += 1

            # Embed + upsert new/changed chunks
            if to_embed:
                try:
                    texts = [c.get("text", "") for c in to_embed]
                    vectors = self._embed_batch(texts)
                    for chunk, vector in zip(to_embed, vectors):
                        try:
                            self._upsert_chunk(chunk, vector)
                            result.chunk_results.append(
                                ChunkEmbeddingResult(chunk_id=chunk["chunk_id"], status=EmbeddingStatus.INDEXED)
                            )
                            result.indexed += 1
                        except Exception as upsert_exc:  # noqa: BLE001
                            result.chunk_results.append(
                                ChunkEmbeddingResult(
                                    chunk_id=chunk["chunk_id"],
                                    status=EmbeddingStatus.FAILED,
                                    error=str(upsert_exc),
                                )
                            )
                            result.failed += 1
                except Exception as embed_exc:  # noqa: BLE001
                    logger.warning("[M6] Embedding batch failed for %s: %s", doc_id, embed_exc)
                    for chunk in to_embed:
                        result.chunk_results.append(
                            ChunkEmbeddingResult(
                                chunk_id=chunk["chunk_id"],
                                status=EmbeddingStatus.FAILED,
                                error=str(embed_exc),
                            )
                        )
                        result.failed += 1

            i += batch_size

        result.duration_seconds = round(time.perf_counter() - t0, 3)
        return result

    def index_ministry(
        self,
        ministry_name: str,
        force: bool = False,
    ) -> MinistryEmbeddingResult:
        """Embed and index all chunk files for one ministry folder."""
        t0 = time.perf_counter()
        ministry_dir = Path(settings.chunk_data_dir) / ministry_name
        result = MinistryEmbeddingResult(ministry=ministry_name)

        chunk_files = sorted(ministry_dir.glob("*_chunks.json"))
        result.total_documents = len(chunk_files)

        for f in chunk_files:
            try:
                doc_result = self.index_document(f, force=force)
                result.results.append(doc_result)
                result.total_chunks += doc_result.total_chunks
                result.indexed += doc_result.indexed
                result.skipped += doc_result.skipped
                result.failed += doc_result.failed
            except Exception as exc:  # noqa: BLE001
                logger.warning("[M6] Failed to index %s: %s", f.name, exc)
                result.errors.append({"file": f.name, "error": str(exc)})

        result.duration_seconds = round(time.perf_counter() - t0, 3)
        return result

    def index_all(self, force: bool = False) -> list[MinistryEmbeddingResult]:
        """Embed and index all ministries in chunk_data_dir."""
        root = Path(settings.chunk_data_dir)
        results = []
        for ministry_dir in sorted(root.iterdir()):
            if ministry_dir.is_dir():
                results.append(self.index_ministry(ministry_dir.name, force=force))
        return results

    # â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
    # SSE streaming  (used by the UI endpoint)
    # â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    def stream_ministry(
        self,
        ministry_name: str,
        force: bool = False,
    ) -> Generator[dict, None, None]:
        """
        Yield progress dicts suitable for SSE streaming while indexing
        all chunk files for *ministry_name*.

        Event types
        â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
        start       â€” embedding begun
        file_start  â€” about to process a specific chunk file
        file_done   â€” chunk file finished (includes per-doc stats)
        done        â€” all files finished (includes ministry totals)
        error       â€” unrecoverable error on a file
        """
        t0 = time.perf_counter()
        ministry_dir = Path(settings.chunk_data_dir) / ministry_name
        chunk_files = sorted(ministry_dir.glob("*_chunks.json")) if ministry_dir.exists() else []

        yield {
            "type": "start",
            "ministry": ministry_name,
            "total_files": len(chunk_files),
            "online": self._online,
        }

        totals = {"indexed": 0, "skipped": 0, "failed": 0, "total_chunks": 0}

        for f in chunk_files:
            yield {"type": "file_start", "file": f.name}
            try:
                doc_result = self.index_document(f, force=force)
                totals["indexed"] += doc_result.indexed
                totals["skipped"] += doc_result.skipped
                totals["failed"] += doc_result.failed
                totals["total_chunks"] += doc_result.total_chunks
                yield {
                    "type": "file_done",
                    "file": f.name,
                    "doc_id": doc_result.doc_id,
                    "total_chunks": doc_result.total_chunks,
                    "indexed": doc_result.indexed,
                    "skipped": doc_result.skipped,
                    "failed": doc_result.failed,
                    "duration_seconds": doc_result.duration_seconds,
                    "warnings": doc_result.warnings,
                }
            except Exception as exc:  # noqa: BLE001
                yield {"type": "error", "file": f.name, "error": str(exc)}

        yield {
            "type": "done",
            "ministry": ministry_name,
            "total_files": len(chunk_files),
            "total_chunks": totals["total_chunks"],
            "indexed": totals["indexed"],
            "skipped": totals["skipped"],
            "failed": totals["failed"],
            "duration_seconds": round(time.perf_counter() - t0, 3),
        }

    def stream_all(self, force: bool = False) -> Generator[dict, None, None]:
        """Yield progress events for all ministries."""
        root = Path(settings.chunk_data_dir)
        ministry_dirs = sorted(d for d in root.iterdir() if d.is_dir()) if root.exists() else []

        yield {
            "type": "start_all",
            "total_ministries": len(ministry_dirs),
            "online": self._online,
        }

        for ministry_dir in ministry_dirs:
            yield from self.stream_ministry(ministry_dir.name, force=force)

        yield {"type": "all_done"}

    def ping(self) -> bool:
        """True if both Vertex AI model and Firestore are available."""
        return self._online

