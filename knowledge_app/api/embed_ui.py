"""
SSE streaming endpoint for the Embedding Engine (Module 6).
GET /embed/ui/stream?ministry_name=<folder>&force=false
"""
from __future__ import annotations

import json
import logging
from pathlib import Path

from fastapi import APIRouter, Query
from fastapi.responses import HTMLResponse, StreamingResponse

from knowledge_app.core.config import settings
from knowledge_app.services.embedding import EmbeddingEngine

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/embed", tags=["embedding"])

# Singleton shared across requests
_embed_engine: EmbeddingEngine | None = None


def _get_engine() -> EmbeddingEngine:
    global _embed_engine
    if _embed_engine is None:
        _embed_engine = EmbeddingEngine()
    return _embed_engine


# â”€â”€ Dashboard UI â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€


@router.get("/ui", response_class=HTMLResponse, include_in_schema=False)
async def embed_ui():
    static = Path(__file__).parent.parent / "static" / "embed_ui.html"
    return HTMLResponse(content=static.read_text(encoding="utf-8"))


# â”€â”€ SSE stream â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€


@router.get("/ui/stream")
async def embed_ui_stream(
    ministry_name: str = Query(default="all", description="Ministry folder name or 'all'"),
    force: bool = Query(default=False, description="Re-embed chunks that are already indexed"),
):
    """
    Server-Sent Events stream for the embedding dashboard.
    Each event: data: {json}\\n\\n
    """
    engine = _get_engine()

    def _event(payload: dict) -> str:
        return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"

    def _stream():
        try:
            if ministry_name == "all":
                for event in engine.stream_all(force=force):
                    yield _event(event)
            else:
                for event in engine.stream_ministry(ministry_name, force=force):
                    yield _event(event)
        except Exception as exc:  # noqa: BLE001
            logger.exception("[M6] SSE stream error")
            yield _event({"type": "error", "error": str(exc)})

    return StreamingResponse(
        _stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


# â”€â”€ Ministry list helper (for dropdown) â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€


@router.get("/ministries", include_in_schema=False)
async def list_embed_ministries():
    """Return ministry folder names that have chunk files available."""
    chunk_root = Path(settings.chunk_data_dir)
    if not chunk_root.exists():
        return []
    return sorted(
        d.name
        for d in chunk_root.iterdir()
        if d.is_dir() and any(d.glob("*_chunks.json"))
    )

