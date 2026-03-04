"""
Search Engine  (Module 7 â€” Retrieval)
â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•
Accepts a natural-language query, embeds it with gemini-embedding-001
(task_type=RETRIEVAL_QUERY), then calls Firestore find_nearest() on the
knowledge_chunks collection for the top-K semantically closest chunks.

Design decisions
â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
â€¢ RETRIEVAL_QUERY task type  â€” asymmetric retrieval; distinct from the
  RETRIEVAL_DOCUMENT type used at index time â†’ better ranking quality.
â€¢ Post-filtering in Python   â€” avoids requiring composite Firestore vector
  indexes. Fetches kÃ—6 candidates then filters/trims to top_k.
â€¢ Deduplication by doc_id    â€” keeps only the single best chunk per source
  document so results stay diverse across different documents.
â€¢ Context window expansion   â€” adjacent chunks (N-1, N+1) are fetched by
  chunk_id arithmetic and surfaced in `context_prev` / `context_next`.
â€¢ Rate-limit retry           â€” identical to M6: honours retryDelay from API.
â€¢ Fully offline-safe         â€” if Firestore or genai are unavailable, returns
  an empty SearchResponse with a warning rather than raising.
"""
from __future__ import annotations

import logging
import re
import time
from typing import Generator

from knowledge_app.core.config import settings
from knowledge_app.models.document import ChunkSearchResult, SearchResponse

logger = logging.getLogger(__name__)

_EMBEDDING_DIM = 768


# â”€â”€ Client initialisers (mirrors M6 pattern) â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

def _init_genai():
    try:
        from google import genai
        from google.oauth2 import service_account

        if settings.google_api_key:
            client = genai.Client(
                api_key=settings.google_api_key,
                http_options={"api_version": "v1beta"},
            )
            logger.info(
                "[M7] Google AI Studio initialised â€” model=%s",
                settings.vertex_embedding_model,
            )
        else:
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
                "[M7] Vertex AI initialised â€” model=%s  project=%s",
                settings.vertex_embedding_model,
                settings.google_project_id,
            )
        return client
    except Exception as exc:  # noqa: BLE001
        logger.warning("[M7] genai client failed to initialise (%s).", exc)
        return None


def _init_firestore():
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

        logger.info(
            "[M7] Firestore client initialised â€” collection=%s",
            settings.firestore_chunks_collection,
        )
        return db
    except Exception as exc:  # noqa: BLE001
        logger.warning("[M7] Firestore client failed (%s).", exc)
        return None


# â”€â”€ Engine â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

class SearchEngine:
    """Module 7 â€” semantic retrieval over the knowledge_chunks collection."""

    def __init__(self) -> None:
        self._genai  = _init_genai()
        self._db     = _init_firestore()
        self._online = self._genai is not None and self._db is not None

    # â”€â”€ Embedding â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    def _embed_query(self, text: str) -> list[float]:
        """
        Embed a search query with task_type=RETRIEVAL_QUERY.
        Distinct from RETRIEVAL_DOCUMENT used at index time â€” gives better
        asymmetric retrieval scores.  Retries up to 5Ã— on 429.
        """
        from google.genai import types

        max_retries = 5
        for attempt in range(max_retries):
            try:
                response = self._genai.models.embed_content(
                    model=settings.vertex_embedding_model,
                    contents=[text],
                    config=types.EmbedContentConfig(
                        task_type="RETRIEVAL_QUERY",
                        output_dimensionality=_EMBEDDING_DIM,
                    ),
                )
                return list(response.embeddings[0].values)
            except Exception as exc:  # noqa: BLE001
                msg = str(exc)
                if "429" in msg or "RESOURCE_EXHAUSTED" in msg:
                    m = re.search(r"[Rr]etry.*?(\d+(?:\.\d+)?)\s*s", msg)
                    delay = float(m.group(1)) + 1.0 if m else (2 ** attempt) * 3.0
                    logger.warning(
                        "[M7] Rate limited â€” sleeping %.1fs (attempt %d/%d).",
                        delay, attempt + 1, max_retries,
                    )
                    time.sleep(delay)
                else:
                    raise
        raise RuntimeError(f"Query embedding failed after {max_retries} retries.")

    # â”€â”€ Firestore helpers â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    def _fetch_chunk(self, chunk_id: str) -> dict | None:
        """Fetch a single chunk document by id, returns None if missing."""
        try:
            doc = (
                self._db
                .collection(settings.firestore_chunks_collection)
                .document(chunk_id)
                .get()
            )
            return doc.to_dict() if doc.exists else None
        except Exception:  # noqa: BLE001
            return None

    def _expand_context(self, chunk_id: str) -> dict:
        """
        Fetch the immediately adjacent chunks (N-1, N+1) using chunk_id
        arithmetic.  chunk_id format: <doc_id>_c<NNNN>  (4-digit, 1-based).

        Returns {"prev": dict | None, "next": dict | None}.
        """
        ctx: dict = {"prev": None, "next": None}
        try:
            base, _, num_str = chunk_id.rpartition("_c")
            if not base:
                return ctx
            num = int(num_str)
            if num > 1:
                ctx["prev"] = self._fetch_chunk(f"{base}_c{(num - 1):04d}")
            ctx["next"] = self._fetch_chunk(f"{base}_c{(num + 1):04d}")
        except Exception:  # noqa: BLE001
            pass
        return ctx

    # â”€â”€ Core search â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    def search(
        self,
        query: str,
        *,
        ministry_slug: str | None = None,
        language: str | None = None,
        document_type: str | None = None,
        top_k: int | None = None,
        include_context: bool = True,
        deduplicate: bool = True,
    ) -> SearchResponse:
        """
        Full semantic search pipeline.

        Parameters
        ----------
        query           : natural-language question (Arabic or English)
        ministry_slug   : restrict to one ministry, e.g. "health"
        language        : restrict by language  "ar" | "en" | "mixed"
        document_type   : restrict by type      "content" | "use_case"
        top_k           : results to return (default: settings.search_top_k)
        include_context : fetch prev/next adjacent chunks for each result
        deduplicate     : keep only the best chunk per source document
        """
        t0 = time.perf_counter()
        k  = top_k or settings.search_top_k
        response = SearchResponse(query=query, top_k=k)

        if not self._online:
            response.warnings.append(
                "Search engine offline â€” Firestore or embedding API unavailable."
            )
            return response

        # 1. Embed the query
        try:
            q_vec = self._embed_query(query)
        except Exception as exc:  # noqa: BLE001
            response.warnings.append(f"Failed to embed query: {exc}")
            return response

        # 2. Vector search â€” over-fetch so post-filters can trim to top_k
        fetch_limit = k * 6 if (ministry_slug or language or document_type) else k * 2

        try:
            from google.cloud.firestore_v1.base_vector_query import DistanceMeasure
            from google.cloud.firestore_v1.vector import Vector

            raw_docs = (
                self._db
                .collection(settings.firestore_chunks_collection)
                .find_nearest(
                    vector_field="embedding",
                    query_vector=Vector(q_vec),
                    distance_measure=DistanceMeasure.COSINE,
                    limit=fetch_limit,
                    distance_result_field="_distance",
                )
                .get()
            )
        except Exception as exc:  # noqa: BLE001
            response.warnings.append(f"Firestore vector search failed: {exc}")
            return response

        # 3. Parse results + apply post-filters
        candidates: list[tuple[float, dict]] = []
        for doc in raw_docs:
            data = doc.to_dict()
            if data is None:
                continue
            dist  = data.pop("_distance", 1.0)          # cosine distance  0=identical
            score = round(max(0.0, 1.0 - dist), 4)      # similarity score 1=identical

            if ministry_slug  and data.get("ministry_slug")  != ministry_slug:  continue
            if language       and data.get("language")        != language:       continue
            if document_type  and data.get("document_type")   != document_type:  continue

            candidates.append((score, data))

        # 4. Sort descending by similarity
        candidates.sort(key=lambda x: x[0], reverse=True)

        # 5. Deduplicate: one chunk per source document (best score wins)
        if deduplicate:
            seen: set[str] = set()
            deduped: list[tuple[float, dict]] = []
            for score, data in candidates:
                doc_id = data.get("doc_id", "")
                if doc_id not in seen:
                    seen.add(doc_id)
                    deduped.append((score, data))
            candidates = deduped

        candidates = candidates[:k]

        # 6. Build ChunkSearchResult objects + optional context expansion
        results: list[ChunkSearchResult] = []
        for rank, (score, data) in enumerate(candidates, start=1):
            chunk_id = data.get("chunk_id", "")
            ctx = self._expand_context(chunk_id) if include_context else {}

            results.append(ChunkSearchResult(
                rank=rank,
                score=score,
                chunk_id=chunk_id,
                doc_id=data.get("doc_id", ""),
                document_title=data.get("document_title"),
                source_path=data.get("source_path", ""),
                ministry=data.get("ministry", ""),
                ministry_slug=data.get("ministry_slug", ""),
                language=data.get("language", "unknown"),
                document_type=data.get("document_type", "content"),
                text=data.get("text", ""),
                section_label=data.get("section_label", ""),
                heading_breadcrumb=data.get("heading_breadcrumb", []),
                chunk_number=data.get("chunk_number", 0),
                total_chunks=data.get("total_chunks", 0),
                token_count=data.get("token_count", 0),
                context_prev=(ctx.get("prev") or {}).get("text"),
                context_next=(ctx.get("next") or {}).get("text"),
            ))

        response.results          = results
        response.total_found      = len(results)
        response.duration_seconds = round(time.perf_counter() - t0, 3)
        return response

    # â”€â”€ Streaming â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    def stream_search(
        self,
        query: str,
        ministry_slug: str | None = None,
        language: str | None = None,
        document_type: str | None = None,
        top_k: int | None = None,
        include_context: bool = True,
    ) -> Generator[dict, None, None]:
        """
        Yield SSE-friendly dicts as the search progresses:
          {"type": "start", ...}
          {"type": "result", rank, score, text, ...}  Ã—N
          {"type": "done",  total_found, duration_seconds, warnings}
        """
        yield {"type": "start", "query": query, "online": self._online}

        response = self.search(
            query,
            ministry_slug=ministry_slug,
            language=language,
            document_type=document_type,
            top_k=top_k,
            include_context=include_context,
        )

        for result in response.results:
            yield {"type": "result", **result.model_dump(mode="json")}

        yield {
            "type": "done",
            "total_found": response.total_found,
            "duration_seconds": response.duration_seconds,
            "warnings": response.warnings,
        }

    def ping(self) -> bool:
        return self._online

