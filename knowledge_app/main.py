from __future__ import annotations

import logging
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import JSONResponse, RedirectResponse

from knowledge_app.core.config import settings
from knowledge_app.models.document import (
    ChunkingResult,
    MinistryChunkingResult,
    MinistryEmbeddingResult,
    NormalizationResult,
    VersionRecord,
    VersionStatus,
)
from knowledge_app.services.chunking import ChunkingEngine
from knowledge_app.services.embedding import EmbeddingEngine
from knowledge_app.services.normalization import NormalizationEngine
from knowledge_app.services.versioning import VersioningEngine
from knowledge_app.services.search import SearchEngine
from knowledge_app.api.normalize_ui import router as ui_router
from knowledge_app.api.chunk_ui import router as chunk_ui_router
from knowledge_app.api.embed_ui import router as embed_ui_router
from knowledge_app.api.search_ui import router as search_ui_router

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

app = FastAPI(
    title="Knowledge Engine Service",
    version="0.2.0",
    description="Dynamic, version-aware national knowledge infrastructure.",
)

# Singleton engines â€“ shared across requests
_engine = NormalizationEngine()
_chunker = ChunkingEngine()
_versioner = VersioningEngine()
_embedder = EmbeddingEngine()
_searcher = SearchEngine()

# Register routers
app.include_router(ui_router)
app.include_router(chunk_ui_router)
app.include_router(embed_ui_router)
app.include_router(search_ui_router)


# â”€â”€ Root redirect â†’ UI â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€


@app.get("/", include_in_schema=False)
async def root():
    return RedirectResponse(url="ui")


# â”€â”€ Health â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€


@app.get("/health", tags=["observability"])
async def health_check():
    firestore_status = "connected" if _versioner.ping() else "unavailable"
    vertex_status    = "connected" if _embedder.ping() else "unavailable"
    return {
        "status": "healthy",
        "service": settings.service_name,
        "firestore": firestore_status,
        "embedding_api": vertex_status,
        "gcp_project": settings.google_project_id or "not_configured",
    }


# â”€â”€ Normalization â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€


@app.post(
    "/normalize/ministry",
    response_model=NormalizationResult,
    tags=["normalization"],
    summary="Normalize all files in a single ministry folder",
)
async def normalize_ministry(ministry_slug: str = Query(..., description="e.g. health, education, transport")):
    """
    Runs the Normalization Engine on every file inside the given ministry
    sub-folder.  Returns structured :class:`NormalizationResult` including
    all cleaned sections and (for TXT files) the parsed use-case links.
    """
    root = Path(settings.ministries_data_dir)
    # Find the folder whose slug matches
    from knowledge_app.services.normalization.detectors.ministry_detector import _FOLDER_TO_SLUG

    slug_to_folder = {v: k for k, v in _FOLDER_TO_SLUG.items()}
    folder_name = slug_to_folder.get(ministry_slug)
    if not folder_name:
        raise HTTPException(status_code=404, detail=f"No ministry mapped to slug '{ministry_slug}'")

    ministry_path = root / folder_name
    if not ministry_path.exists():
        raise HTTPException(status_code=404, detail=f"Directory not found: {ministry_path}")

    result = _engine.normalize_directory(ministry_path)
    return result


@app.post(
    "/normalize/all",
    response_model=list[NormalizationResult],
    tags=["normalization"],
    summary="Normalize ALL ministry folders",
)
async def normalize_all():
    """
    Runs the Normalization Engine across every ministry folder.
    This is a long-running operation â€“ suitable for an initial pipeline run.
    """
    root = Path(settings.ministries_data_dir)
    if not root.exists():
        raise HTTPException(status_code=500, detail=f"Ministries data directory not found: {root}")

    results = _engine.normalize_all_ministries(root)
    return results


# â”€â”€ Chunking â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€


@app.post(
    "/chunk/ministry",
    response_model=MinistryChunkingResult,
    tags=["chunking"],
    summary="Normalize + chunk all files in a single ministry folder",
)
async def chunk_ministry(
    ministry_slug: str = Query(..., description="e.g. health, education, transport"),
):
    """
    Runs Normalization (M3) then Chunking (M5) on every file in the given
    ministry folder.  Returns a :class:`MinistryChunkingResult` where every
    document's chunks carry full 4-layer metadata (identity, breadcrumb,
    provenance, quality signals).
    """
    root = Path(settings.ministries_data_dir)
    from knowledge_app.services.normalization.detectors.ministry_detector import _FOLDER_TO_SLUG

    slug_to_folder = {v: k for k, v in _FOLDER_TO_SLUG.items()}
    folder_name = slug_to_folder.get(ministry_slug)
    if not folder_name:
        raise HTTPException(status_code=404, detail=f"No ministry mapped to slug '{ministry_slug}'")

    ministry_path = root / folder_name
    if not ministry_path.exists():
        raise HTTPException(status_code=404, detail=f"Directory not found: {ministry_path}")

    norm_result = _engine.normalize_directory(ministry_path)
    chunk_result = _chunk_with_versioning(norm_result)
    return chunk_result


@app.post(
    "/chunk/all",
    response_model=list[MinistryChunkingResult],
    tags=["chunking"],
    summary="Normalize + chunk ALL ministry folders",
)
async def chunk_all():
    """
    Runs Normalization (M3) then Chunking (M5) across every ministry folder.
    Long-running â€” suitable for a full pipeline refresh before embedding.
    """
    root = Path(settings.ministries_data_dir)
    if not root.exists():
        raise HTTPException(status_code=500, detail=f"Ministries data directory not found: {root}")

    norm_results = _engine.normalize_all_ministries(root)
    return [_chunk_with_versioning(nr) for nr in norm_results]


# â”€â”€ Versions â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€


@app.get(
    "/versions/{doc_id}",
    response_model=list[VersionRecord],
    tags=["versioning"],
    summary="Return the full version history for a document",
)
async def get_versions(doc_id: str):
    history = _versioner.get_history(doc_id)
    if not history:
        raise HTTPException(
            status_code=404,
            detail=f"No version history found for doc_id '{doc_id}'. "
                   "Run /chunk/ministry first to record versions.",
        )
    return history


# â”€â”€ Embedding â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€


@app.post(
    "/embed/ministry",
    response_model=MinistryEmbeddingResult,
    tags=["embedding"],
    summary="Embed and index all chunk files for a single ministry",
)
async def embed_ministry(
    ministry_name: str = Query(..., description="Ministry folder name, e.g. 'ministry of health'"),
    force: bool = Query(default=False, description="Re-embed chunks already in Firestore"),
):
    ministry_dir = Path(settings.chunk_data_dir) / ministry_name
    if not ministry_dir.exists():
        raise HTTPException(status_code=404, detail=f"No chunk directory found for '{ministry_name}'")
    return _embedder.index_ministry(ministry_name, force=force)


@app.post(
    "/embed/all",
    response_model=list[MinistryEmbeddingResult],
    tags=["embedding"],
    summary="Embed and index ALL ministry chunk files",
)
async def embed_all(
    force: bool = Query(default=False, description="Re-embed chunks already in Firestore"),
):
    return _embedder.index_all(force=force)


# â”€â”€ Internal helpers â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€


def _chunk_with_versioning(norm_result: NormalizationResult) -> MinistryChunkingResult:
    """
    Run M4 versioning check on every document in *norm_result*, then pass only
    NEW or CHANGED documents to the chunking engine.  UNCHANGED documents are
    appended to the result with a zero-chunk warning so the caller can see them.
    """
    docs_to_chunk = []
    skipped = []

    for doc in norm_result.documents:
        status = _versioner.check(doc)
        if status == VersionStatus.UNCHANGED:
            skipped.append(doc)
            logger.info("[M4] Skipping %s â€” content unchanged.", doc.doc_id)
        else:
            _versioner.record(doc, status)
            docs_to_chunk.append(doc)

    filtered = norm_result.model_copy(
        update={
            "documents": docs_to_chunk,
            "total_files": len(docs_to_chunk),
            "successful": len(docs_to_chunk),
        }
    )

    result = _chunker.chunk_directory(filtered)

    # Append zero-chunk placeholder entries for skipped documents
    for doc in skipped:
        result.results.append(
            ChunkingResult(
                doc_id=doc.doc_id,
                document_title=doc.title,
                ministry=doc.ministry,
                ministry_slug=doc.ministry_slug,
                document_type=doc.document_type,
                source_path=doc.source_path,
                total_chunks=0,
                warnings=["skipped: content unchanged (M4 versioning)"],
            )
        )
    result.total_documents = len(norm_result.documents)

    return result

