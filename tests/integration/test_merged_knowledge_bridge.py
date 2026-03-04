from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app.domain.contracts import KnowledgeChunk, RetrieveResponse
from app.main import create_app
from knowledge_app.core.config import settings as knowledge_settings


def test_knowledge_service_is_mounted() -> None:
    app = create_app()
    with TestClient(app) as client:
        response = client.get("/knowledge/health")
        assert response.status_code == 200
        body = response.json()
        assert body["service"] == knowledge_settings.service_name


def test_retrieve_endpoint_and_query_use_internal_knowledge_adapter() -> None:
    app = create_app()
    with TestClient(app) as client:
        container = app.state.container

        async def fake_retrieve(query: str, top_k: int) -> RetrieveResponse:
            return RetrieveResponse(
                chunks=[
                    KnowledgeChunk(
                        source_id="src-001",
                        chunk_id="chunk-001",
                        text=f"Latest legal guidance for: {query}",
                        relevance_score=0.98,
                        metadata={"is_latest": True, "effective_date": "2026-01-01"},
                    )
                ],
                metadata={"stubbed": True, "top_k": top_k},
            )

        container.knowledge.retrieve = fake_retrieve

        retrieve_response = client.post("/retrieve", json={"query": "employee law", "top_k": 3})
        assert retrieve_response.status_code == 200
        retrieve_body = retrieve_response.json()
        assert retrieve_body["chunks"][0]["source_id"] == "src-001"
        assert retrieve_body["metadata"]["stubbed"] is True

        query_response = client.post(
            "/api/v1/query",
            json={
                "user_id": "merged_user",
                "conversation_id": "merged_conv",
                "question": "What is the latest employee law in Jordan?",
                "output_controls": {"include_evidence": True, "include_confidence": True},
            },
        )
        assert query_response.status_code == 200
        query_body = query_response.json()
        assert query_body["citations"]
        assert query_body["citations"][0]["source_id"] == "src-001"


def test_ingest_pipeline_runs_without_embedding(tmp_path: Path) -> None:
    ministries_dir = tmp_path / "ministries"
    normalized_dir = tmp_path / "normalized"
    chunks_dir = tmp_path / "chunks"
    ministry_folder = ministries_dir / "ministry of water"
    ministry_folder.mkdir(parents=True)
    (ministry_folder / "use_case_notes.txt").write_text(
        "Document: law_2026.pdf\nUse Cases:\n- Explain latest updates.\n- Compare with previous version.",
        encoding="utf-8",
    )

    old_ministries = knowledge_settings.ministries_data_dir
    old_normalized = knowledge_settings.normalized_data_dir
    old_chunks = knowledge_settings.chunk_data_dir
    try:
        knowledge_settings.ministries_data_dir = ministries_dir
        knowledge_settings.normalized_data_dir = normalized_dir
        knowledge_settings.chunk_data_dir = chunks_dir

        app = create_app()
        with TestClient(app) as client:
            response = client.post("/ingest", json={"ministry_slug": "water", "embed": False})
            assert response.status_code == 200
            body = response.json()
            assert body["status"] == "ok"
            assert body["results"]
            assert body["results"][0]["normalized"]["total_files"] == 1
    finally:
        knowledge_settings.ministries_data_dir = old_ministries
        knowledge_settings.normalized_data_dir = old_normalized
        knowledge_settings.chunk_data_dir = old_chunks

