"""
Search API router  (Module 7 â€” Retrieval)
â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•
Endpoints
â”€â”€â”€â”€â”€â”€â”€â”€â”€
GET  /search                â†’ JSON semantic search  (REST API)
GET  /search/ui             â†’ Browser search interface
GET  /search/ui/stream      â†’ SSE stream of ranked results  (used by UI)
GET  /search/ministries     â†’ list of indexable ministry folder names
"""
from __future__ import annotations

import json
import logging
from pathlib import Path

from fastapi import APIRouter, Query
from fastapi.responses import HTMLResponse, StreamingResponse

from knowledge_app.core.config import settings
from knowledge_app.models.document import SearchResponse
from knowledge_app.services.search import SearchEngine

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/search", tags=["search"])

_engine: SearchEngine | None = None


def _get_engine() -> SearchEngine:
    global _engine
    if _engine is None:
        _engine = SearchEngine()
    return _engine


def _event(payload: dict) -> str:
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


# â”€â”€ REST endpoint â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

@router.get(
    "",
    response_model=SearchResponse,
    summary="Semantic search over indexed knowledge chunks",
    description=(
        "Embeds the query with `gemini-embedding-001` (RETRIEVAL_QUERY task), "
        "performs Firestore vector search, and returns ranked, deduplicated results. "
        "Each result includes the matching chunk text plus optional adjacent-chunk context."
    ),
)
async def search(
    q: str = Query(..., description="Natural-language query (Arabic or English)"),
    ministry: str | None = Query(default=None, description="Filter by ministry slug, e.g. `health`"),
    language: str | None = Query(default=None, description="Filter by language: `ar` | `en` | `mixed`"),
    document_type: str | None = Query(default=None, description="Filter by type: `content` | `use_case`"),
    top_k: int = Query(default=0, ge=0, le=50, description="Results to return (0 = server default)"),
    context: bool = Query(default=True, description="Include adjacent-chunk context in results"),
):
    return _get_engine().search(
        q,
        ministry_slug=ministry or None,
        language=language or None,
        document_type=document_type or None,
        top_k=top_k if top_k > 0 else None,
        include_context=context,
    )


# â”€â”€ SSE stream (used by /search/ui) â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

@router.get("/ui/stream", include_in_schema=False)
async def search_stream(
    q: str = Query(default=""),
    ministry: str = Query(default=""),
    language: str = Query(default=""),
    document_type: str = Query(default=""),
    top_k: int = Query(default=0),
    context: bool = Query(default=True),
):
    engine = _get_engine()

    def _stream():
        if not q.strip():
            yield _event({"type": "error", "error": "Empty query."})
            return
        try:
            for ev in engine.stream_search(
                q.strip(),
                ministry_slug=ministry.strip() or None,
                language=language.strip() or None,
                document_type=document_type.strip() or None,
                top_k=top_k if top_k > 0 else None,
                include_context=context,
            ):
                yield _event(ev)
        except Exception as exc:  # noqa: BLE001
            logger.exception("[M7] SSE stream error")
            yield _event({"type": "error", "error": str(exc)})

    return StreamingResponse(
        _stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# â”€â”€ HTML UI â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

@router.get("/ui", response_class=HTMLResponse, include_in_schema=False)
async def search_ui():
    html_path = Path(__file__).parent.parent / "static" / "search_ui.html"
    return HTMLResponse(content=html_path.read_text(encoding="utf-8"))


@router.get("/ministries", include_in_schema=False)
async def list_search_ministries():
    chunk_root = Path(settings.chunk_data_dir)
    if not chunk_root.exists():
        return []
    return sorted(
        d.name for d in chunk_root.iterdir()
        if d.is_dir() and any(d.glob("*_chunks.json"))
    )

