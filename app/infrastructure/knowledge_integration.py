from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
from typing import Any

from app.domain.contracts import (
    KnowledgeChunk,
    RetrieveResponse,
    SourceRecord,
    SourcesResponse,
    VersionRecord,
    VersionsResponse,
)
from knowledge_app.core.config import settings as knowledge_settings
from knowledge_app.models.document import ChunkingResult, NormalizationResult, VersionStatus
from knowledge_app.services.chunking import ChunkingEngine
from knowledge_app.services.embedding import EmbeddingEngine
from knowledge_app.services.normalization import NormalizationEngine
from knowledge_app.services.normalization.detectors.ministry_detector import _FOLDER_TO_SLUG, _slugify
from knowledge_app.services.search import SearchEngine
from knowledge_app.services.versioning import VersioningEngine

logger = logging.getLogger(__name__)


class InProcessKnowledgeClient:
    """
    Internal adapter that exposes Team-1 capabilities using Team-2 contracts.
    """

    def __init__(self) -> None:
        self._search = SearchEngine()
        self._versioning = VersioningEngine()
        self._normalization = NormalizationEngine()
        self._chunking = ChunkingEngine()
        self._embedding = EmbeddingEngine()

    async def retrieve(self, query: str, top_k: int) -> RetrieveResponse:
        return await asyncio.to_thread(self._retrieve_sync, query, top_k)

    def _retrieve_sync(self, query: str, top_k: int) -> RetrieveResponse:
        search = self._search.search(
            query,
            top_k=max(1, top_k),
            include_context=True,
            deduplicate=False,
        )
        chunks = [
            KnowledgeChunk(
                source_id=(item.source_path or item.doc_id),
                chunk_id=item.chunk_id,
                text=item.text,
                relevance_score=item.score,
                metadata={
                    "doc_id": item.doc_id,
                    "document_title": item.document_title,
                    "ministry": item.ministry,
                    "ministry_slug": item.ministry_slug,
                    "language": item.language,
                    "document_type": item.document_type,
                    "chunk_number": item.chunk_number,
                    "total_chunks": item.total_chunks,
                    "heading_breadcrumb": item.heading_breadcrumb,
                    "section_label": item.section_label,
                    "context_prev": item.context_prev,
                    "context_next": item.context_next,
                },
            )
            for item in search.results
        ]
        return RetrieveResponse(
            chunks=chunks,
            metadata={
                "total_found": search.total_found,
                "duration_seconds": search.duration_seconds,
                "warnings": search.warnings,
            },
        )

    async def get_sources(self) -> SourcesResponse:
        return await asyncio.to_thread(self._get_sources_sync)

    def _get_sources_sync(self) -> SourcesResponse:
        sources: list[SourceRecord] = []

        # Try Firestore source registry first.
        db = getattr(self._versioning, "_db", None)
        if db is not None:
            try:
                docs = db.collection(knowledge_settings.firestore_sources_collection).limit(200).stream()
                for doc in docs:
                    data = doc.to_dict() or {}
                    sources.append(
                        SourceRecord(
                            source_id=str(data.get("source_id") or doc.id),
                            name=str(data.get("name") or data.get("title") or doc.id),
                            metadata=data,
                        )
                    )
            except Exception as exc:  # noqa: BLE001
                logger.warning("Failed to read Firestore sources collection: %s", exc)

        # Fallback to local ministry folders if no registry entries exist.
        if not sources:
            root = Path(knowledge_settings.ministries_data_dir)
            if root.exists():
                for folder in sorted(path for path in root.iterdir() if path.is_dir()):
                    slug = _FOLDER_TO_SLUG.get(folder.name.lower(), _slugify(folder.name.lower()))
                    sources.append(
                        SourceRecord(
                            source_id=slug,
                            name=folder.name,
                            metadata={"type": "ministry_folder", "path": str(folder)},
                        )
                    )

        return SourcesResponse(sources=sources)

    async def get_versions(self) -> VersionsResponse:
        return await asyncio.to_thread(self._get_versions_sync)

    def _get_versions_sync(self) -> VersionsResponse:
        versions: list[VersionRecord] = []

        db = getattr(self._versioning, "_db", None)
        if db is not None:
            try:
                docs = db.collection(knowledge_settings.firestore_versions_collection).limit(200).stream()
                for doc in docs:
                    data = doc.to_dict() or {}
                    versions.append(
                        VersionRecord(
                            version_id=str(data.get("doc_id") or doc.id),
                            timestamp=str(data.get("normalized_at") or ""),
                            metadata={
                                "status": data.get("status"),
                                "version_number": data.get("version_number"),
                                "source_path": data.get("source_path"),
                                "ministry_slug": data.get("ministry_slug"),
                            },
                        )
                    )
            except Exception as exc:  # noqa: BLE001
                logger.warning("Failed to read Firestore version collection: %s", exc)

        return VersionsResponse(versions=versions)

    async def ingest(
        self,
        *,
        ministry_slug: str | None = None,
        embed: bool = True,
        force_embed: bool = False,
    ) -> dict[str, Any]:
        return await asyncio.to_thread(
            self._ingest_sync,
            ministry_slug=ministry_slug,
            embed=embed,
            force_embed=force_embed,
        )

    def _ingest_sync(
        self,
        *,
        ministry_slug: str | None,
        embed: bool,
        force_embed: bool,
    ) -> dict[str, Any]:
        ministries = self._resolve_ministry_paths(ministry_slug=ministry_slug)
        if not ministries:
            return {
                "status": "error",
                "message": "No matching ministry folders were found.",
                "ministry_slug": ministry_slug,
                "results": [],
            }

        normalized_root = Path(knowledge_settings.normalized_data_dir)
        chunk_root = Path(knowledge_settings.chunk_data_dir)
        normalized_root.mkdir(parents=True, exist_ok=True)
        chunk_root.mkdir(parents=True, exist_ok=True)

        results: list[dict[str, Any]] = []
        for ministry_path in ministries:
            normalized = self._normalization.normalize_directory(ministry_path)
            chunked = self._chunk_with_versioning(normalized)

            ministry_norm_dir = normalized_root / ministry_path.name
            ministry_chunk_dir = chunk_root / ministry_path.name
            ministry_norm_dir.mkdir(parents=True, exist_ok=True)
            ministry_chunk_dir.mkdir(parents=True, exist_ok=True)

            for doc in normalized.documents:
                stem = Path(doc.source_path).stem
                out_path = ministry_norm_dir / f"{stem}.json"
                out_path.write_text(
                    json.dumps(doc.model_dump(mode="json"), ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )

            for result in chunked.results:
                stem = Path(result.source_path).stem
                out_path = ministry_chunk_dir / f"{stem}_chunks.json"
                out_path.write_text(
                    json.dumps(result.model_dump(mode="json"), ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )

            embedding_result: dict[str, Any] | None = None
            if embed:
                embedding = self._embedding.index_ministry(ministry_path.name, force=force_embed)
                embedding_result = embedding.model_dump(mode="json")

            results.append(
                {
                    "ministry": normalized.ministry,
                    "ministry_folder": ministry_path.name,
                    "normalized": normalized.model_dump(mode="json"),
                    "chunked": chunked.model_dump(mode="json"),
                    "embedded": embedding_result,
                }
            )

        return {
            "status": "ok",
            "ministry_slug": ministry_slug,
            "results": results,
            "embed": embed,
            "force_embed": force_embed,
        }

    def _resolve_ministry_paths(self, *, ministry_slug: str | None) -> list[Path]:
        root = Path(knowledge_settings.ministries_data_dir)
        if not root.exists():
            return []

        folders = sorted(path for path in root.iterdir() if path.is_dir())
        if not ministry_slug or ministry_slug == "all":
            return folders

        matched: list[Path] = []
        for folder in folders:
            slug = _FOLDER_TO_SLUG.get(folder.name.lower(), _slugify(folder.name.lower()))
            if slug == ministry_slug:
                matched.append(folder)
        return matched

    def _chunk_with_versioning(self, norm_result: NormalizationResult):
        docs_to_chunk = []
        skipped = []

        for doc in norm_result.documents:
            status = self._versioning.check(doc)
            if status == VersionStatus.UNCHANGED:
                skipped.append(doc)
            else:
                self._versioning.record(doc, status)
                docs_to_chunk.append(doc)

        filtered = norm_result.model_copy(
            update={
                "documents": docs_to_chunk,
                "total_files": len(docs_to_chunk),
                "successful": len(docs_to_chunk),
            }
        )
        result = self._chunking.chunk_directory(filtered)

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
                    warnings=["skipped: content unchanged (versioning)"],
                )
            )
        result.total_documents = len(norm_result.documents)
        return result
