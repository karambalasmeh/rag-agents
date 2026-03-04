"""
Normalization UI router.
Provides:
  GET  /ui          â†’ serves the HTML interface
  GET  /ui/stream   â†’ SSE stream for live progress
  GET  /ui/ministries â†’ list of all available ministry slugs + labels
"""

from __future__ import annotations

import json
import logging
from pathlib import Path

from fastapi import APIRouter, Query
from fastapi.responses import HTMLResponse, StreamingResponse

from knowledge_app.core.config import settings
from knowledge_app.services.normalization import NormalizationEngine
from knowledge_app.services.normalization.detectors.ministry_detector import _FOLDER_TO_SLUG, _slugify

logger = logging.getLogger(__name__)
router = APIRouter(tags=["ui"])

_engine = NormalizationEngine()


def _find_folder(root: Path, slug: str) -> str | None:
    """Scan root for a sub-folder whose slug matches; return folder name or None."""
    if not root.exists():
        return None
    for path in root.iterdir():
        if path.is_dir():
            folder_slug = _FOLDER_TO_SLUG.get(path.name.lower(), _slugify(path.name.lower()))
            if folder_slug == slug:
                return path.name
    return None


# â”€â”€ Ministry list (used to populate the dropdown) â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€


@router.get("/ui/ministries")
def list_ministries(
    input_dir: str = Query(default="", description="Custom input directory (empty = use default)"),
):
    """Scans the input directory and returns one entry per sub-folder found."""
    root = Path(input_dir.strip()) if input_dir.strip() else Path(settings.ministries_data_dir)
    result = []
    if root.exists():
        for path in sorted(root.iterdir()):
            if not path.is_dir():
                continue
            folder = path.name
            slug = _FOLDER_TO_SLUG.get(folder.lower(), _slugify(folder.lower()))
            result.append({
                "slug": slug,
                "label": folder.title(),
                "exists": True,
            })
    return {"ministries": result, "input_dir": str(root)}


# â”€â”€ SSE streaming endpoint â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€


@router.get("/ui/stream")
def stream_normalization(
    ministry_slug: str = Query(default="all", description="ministry slug or 'all'"),
    input_dir: str = Query(default="", description="Custom input directory (empty = use default)"),
    output_dir: str = Query(default="", description="Directory to save JSON output (empty = don't save)"),
):
    """
    Server-Sent Events stream.  The UI connects here and receives live
    progress events as JSON.

    Event format (text/event-stream):
        data: {"type": "start"|"file"|"done"|..., ...}

    If output_dir is provided, every normalized document is saved as
    <output_dir>/<ministry_folder>/<filename>.json
    """
    root = Path(input_dir.strip()) if input_dir.strip() else Path(settings.ministries_data_dir)
    out = Path(output_dir.strip()) if output_dir.strip() else None

    def generate():
        try:
            if ministry_slug == "all":
                gen = _engine.stream_all_ministries(root, output_dir=out)
            else:
                folder = _find_folder(root, ministry_slug)
                if not folder:
                    yield f"data: {json.dumps({'type': 'error', 'message': f'Unknown slug: {ministry_slug}'})}\n\n"
                    return
                ministry_path = root / folder
                if not ministry_path.exists():
                    yield f"data: {json.dumps({'type': 'error', 'message': f'Folder not found: {ministry_path}'})}\n\n"
                    return
                gen = _engine.stream_directory(ministry_path, output_dir=out)

            for event in gen:
                yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"

        except Exception as exc:
            logger.exception("SSE stream error")
            yield f"data: {json.dumps({'type': 'error', 'message': str(exc)})}\n\n"

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",  # disable nginx buffering
        },
    )


# â”€â”€ HTML UI â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€


@router.get("/ui", response_class=HTMLResponse)
def normalization_ui():
    """Serves the normalization dashboard."""
    html_path = Path(__file__).parent.parent / "static" / "normalize_ui.html"
    return HTMLResponse(content=html_path.read_text(encoding="utf-8"))

