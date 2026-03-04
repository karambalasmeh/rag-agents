from __future__ import annotations

from pydantic import BaseModel, Field
from fastapi import APIRouter, Depends, HTTPException

from app.api.dependencies import get_container
from app.domain.contracts import RetrieveRequest, RetrieveResponse, SourcesResponse, VersionsResponse
from app.infrastructure.bootstrap import ServiceContainer

router = APIRouter(tags=["knowledge-bridge"])


class IngestRequest(BaseModel):
    ministry_slug: str | None = Field(default="all", description="Slug from ministry detector or 'all'.")
    embed: bool = Field(default=True, description="Run embedding/indexing after chunking.")
    force_embed: bool = Field(default=False, description="Re-index existing chunks.")


@router.post("/retrieve", response_model=RetrieveResponse)
async def retrieve(
    req: RetrieveRequest,
    container: ServiceContainer = Depends(get_container),
) -> RetrieveResponse:
    result = await container.integrations.retrieve(req.query, req.top_k)
    return result.data


@router.get("/sources", response_model=SourcesResponse)
async def sources(container: ServiceContainer = Depends(get_container)) -> SourcesResponse:
    if container.knowledge is None:
        return SourcesResponse(sources=[])
    return await container.knowledge.get_sources()


@router.get("/versions", response_model=VersionsResponse)
async def versions(container: ServiceContainer = Depends(get_container)) -> VersionsResponse:
    if container.knowledge is None:
        return VersionsResponse(versions=[])
    return await container.knowledge.get_versions()


@router.post("/ingest")
async def ingest(req: IngestRequest, container: ServiceContainer = Depends(get_container)) -> dict:
    if container.knowledge is None:
        raise HTTPException(status_code=503, detail="Internal knowledge adapter is disabled.")
    return await container.knowledge.ingest(
        ministry_slug=req.ministry_slug,
        embed=req.embed,
        force_embed=req.force_embed,
    )


@router.get("/knowledge/internal_health")
async def knowledge_health(container: ServiceContainer = Depends(get_container)) -> dict:
    if container.knowledge is None:
        return {"status": "disabled", "internal_adapter": False}

    return {
        "status": "ok",
        "internal_adapter": True,
        "search_online": container.knowledge._search.ping(),  # noqa: SLF001
        "versioning_online": container.knowledge._versioning.ping(),  # noqa: SLF001
        "embedding_online": container.knowledge._embedding.ping(),  # noqa: SLF001
    }
