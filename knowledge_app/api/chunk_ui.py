"""
Chunking UI router.
Provides:
  GET  /chunk/ui             â†’ serves the HTML interface
  GET  /chunk/ui/ministries  â†’ list of available ministry slugs from normalized data dir
  GET  /chunk/ui/stream      â†’ SSE stream for live chunking progress

Input source
â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
Chunking reads from *already-normalized* JSON files produced by the
Normalization Engine (Module 3).  Default location:
    docs/normalized/<ministry folder>/<stem>.json

Each JSON file is a serialized NormalizedDocument. The chunking engine
never re-runs normalization â€” it just deserializes and chunks.
"""

from __future__ import annotations

import json
import logging
import time
from pathlib import Path

from fastapi import APIRouter, Query
from fastapi.responses import HTMLResponse, StreamingResponse

from knowledge_app.core.config import settings
from knowledge_app.models.document import NormalizedDocument, NormalizationResult
from knowledge_app.services.chunking import ChunkingEngine
from knowledge_app.services.normalization.detectors.ministry_detector import _FOLDER_TO_SLUG, _slugify

logger = logging.getLogger(__name__)
router = APIRouter(tags=["chunking-ui"])


# â”€â”€ Helpers â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€


def _load_normalized_ministry(ministry_path: Path) -> NormalizationResult:
    """
    Load all NormalizedDocument JSON files from a ministry sub-folder and
    assemble them into a NormalizationResult.
    """
    documents: list[NormalizedDocument] = []
    errors: list[dict[str, str]] = []

    for json_file in sorted(ministry_path.glob("*.json")):
        try:
            data = json.loads(json_file.read_text(encoding="utf-8"))
            documents.append(NormalizedDocument.model_validate(data))
        except Exception as exc:
            logger.warning("Could not load %s: %s", json_file.name, exc)
            errors.append({"file": json_file.name, "error": str(exc)})

    return NormalizationResult(
        ministry=ministry_path.name,
        total_files=len(documents) + len(errors),
        successful=len(documents),
        failed=len(errors),
        documents=documents,
        errors=errors,
        duration_seconds=0.0,
    )


def _event(data: dict) -> str:
    return f"data: {json.dumps(data, ensure_ascii=False)}\n\n"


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


# â”€â”€ Ministry list â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€


@router.get("/chunk/ui/ministries")
def list_ministries_for_chunking(
    input_dir: str = Query(default="", description="Normalized data directory (empty = use default)"),
):
    """
    Scans the normalized data directory and returns one entry per sub-folder
    that contains at least one .json file.
    """
    root = Path(input_dir.strip()) if input_dir.strip() else Path(settings.normalized_data_dir)
    result = []
    if root.exists():
        for path in sorted(root.iterdir()):
            if not path.is_dir():
                continue
            folder = path.name
            slug = _FOLDER_TO_SLUG.get(folder.lower(), _slugify(folder.lower()))
            json_count = len(list(path.glob("*.json")))
            result.append({
                "slug": slug,
                "label": folder.title(),
                "exists": json_count > 0,
                "json_count": json_count,
            })
    return {"ministries": result, "input_dir": str(root)}


# â”€â”€ SSE streaming endpoint â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€


@router.get("/chunk/ui/stream")
def stream_chunking(
    ministry_slug: str = Query(default="all", description="ministry slug or 'all'"),
    input_dir: str = Query(default="", description="Normalized data directory (empty = use default)"),
    output_dir: str = Query(default="", description="Directory to save chunk JSON output"),
    # â”€â”€ Chunking settings (0 / 0.0 = fall back to config defaults) â”€â”€â”€â”€â”€â”€â”€
    max_tokens: int = Query(default=0, description="Max tokens per chunk (0 = default 512)"),
    overlap_tokens: int = Query(default=0, description="Overlap tokens (0 = default 75)"),
    min_tokens: int = Query(default=0, description="Min tokens before merging (0 = default 30)"),
    semantic_threshold: float = Query(default=0.0, description="Cosine drop threshold (0 = default 0.35)"),
    semantic_window: int = Query(default=0, description="Smoothing window size (0 = default 2)"),
):
    """
    Server-Sent Events stream for the Chunking UI.

    Reads pre-normalized JSON files â†’ chunks them â†’ emits progress events.
    Does NOT re-run normalization.
    """
    root = Path(input_dir.strip()) if input_dir.strip() else Path(settings.normalized_data_dir)
    out  = Path(output_dir.strip()) if output_dir.strip() else None

    engine_kwargs: dict = {}
    if max_tokens > 0:
        engine_kwargs["max_tokens"] = max_tokens
    if overlap_tokens > 0:
        engine_kwargs["overlap_tokens"] = overlap_tokens
    if min_tokens > 0:
        engine_kwargs["min_tokens"] = min_tokens
    if semantic_threshold > 0.0:
        engine_kwargs["semantic_threshold"] = semantic_threshold
    if semantic_window > 0:
        engine_kwargs["semantic_window"] = semantic_window

    chunker = ChunkingEngine(**engine_kwargs)

    def generate():
        try:
            if ministry_slug == "all":
                yield from _stream_all(root, out, chunker)
            else:
                folder = _find_folder(root, ministry_slug)
                if not folder:
                    yield _event({"type": "error", "message": f"Unknown slug: {ministry_slug}"})
                    return
                ministry_path = root / folder
                if not ministry_path.exists():
                    yield _event({"type": "error", "message": f"Normalized folder not found: {ministry_path}"})
                    return
                yield from _stream_one(ministry_path, out, chunker)
        except Exception as exc:
            logger.exception("Chunk SSE stream error")
            yield _event({"type": "error", "message": str(exc)})

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# â”€â”€ HTML UI â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€


@router.get("/chunk/ui", response_class=HTMLResponse)
def chunking_ui():
    """Serves the Chunking Engine dashboard."""
    html_path = Path(__file__).parent.parent / "static" / "chunk_ui.html"
    return HTMLResponse(content=html_path.read_text(encoding="utf-8"))


# â”€â”€ Internal stream helpers â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€


def _stream_one(ministry_path: Path, out: Path | None, chunker: ChunkingEngine):
    """Load normalized docs from JSON files, chunk them, yield SSE strings."""
    norm_result = _load_normalized_ministry(ministry_path)

    if not norm_result.documents:
        yield _event({"type": "error", "message": f"No normalized JSON files found in: {ministry_path}"})
        return

    for ev in chunker.stream_directory(norm_result, output_dir=out):
        if ev["type"] == "chunk_start":
            yield _event({**ev, "type": "start"})
        elif ev["type"] == "chunk_done":
            yield _event({**ev, "type": "done"})
        else:
            yield _event(ev)


def _stream_all(root: Path, out: Path | None, chunker: ChunkingEngine):
    """Load + chunk all ministry folders that have normalized JSON files."""
    folders = [
        (_FOLDER_TO_SLUG.get(p.name.lower(), _slugify(p.name.lower())), p.name)
        for p in sorted(root.iterdir())
        if p.is_dir() and any(p.glob("*.json"))
    ] if root.exists() else []
    total_ministries = len(folders)
    global_start = time.time()
    total_chunks = total_ok = total_failed = 0

    yield _event({"type": "all_start", "total_ministries": total_ministries})

    for idx, (slug, folder) in enumerate(folders, start=1):
        ministry_path = root / folder
        yield _event({
            "type": "ministry_start",
            "ministry": folder,
            "index": idx,
            "total_ministries": total_ministries,
        })

        try:
            norm_result = _load_normalized_ministry(ministry_path)
            for ev in chunker.stream_directory(norm_result, output_dir=out):
                if ev["type"] == "chunk_start":
                    pass
                elif ev["type"] == "chunk_done":
                    total_chunks += ev.get("total_chunks", 0)
                    total_ok     += ev.get("successful", 0)
                    total_failed += ev.get("failed", 0)
                    yield _event({**ev, "type": "ministry_done", "ministry": folder})
                else:
                    yield _event(ev)
        except Exception as exc:
            logger.exception("Failed to process ministry %s", folder)
            yield _event({"type": "ministry_done", "ministry": folder, "error": str(exc)})

    yield _event({
        "type": "all_done",
        "total_chunks": total_chunks,
        "successful": total_ok,
        "failed": total_failed,
        "duration": round(time.time() - global_start, 3),
    })

