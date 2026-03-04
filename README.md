# RAG&Agents

Merged FastAPI application that combines:
- Team 2 `agent-service` (multi-agent orchestration)
- Team 1 `knowledge-service` (normalization/chunking/embedding/search)

This folder is a self-contained integration app and keeps both service codebases without dropping features.

## What Was Merged

- `app/`: Team 2 agent-service code (primary API and orchestration).
- `knowledge_app/`: Team 1 knowledge-service code (namespaced from `app.*` to `knowledge_app.*` to avoid import conflicts).
- In-process knowledge adapter: Agent retrieval now calls knowledge engines directly (no network hop required between the two).
- Compatibility endpoints added at root:
  - `POST /retrieve`
  - `GET /sources`
  - `GET /versions`
  - `POST /ingest`
- Knowledge service is also mounted under `/knowledge` (full Team-1 surface preserved).

## API Surface

### Agent endpoints (unchanged)
- `POST /api/v1/query`
- `POST /api/v1/delegate`
- `POST /api/v1/confidence`
- `POST /api/v1/validate`
- `POST /api/v1/explain_decision`
- `PUT /api/v1/users/{user_id}/personalization`
- `GET /api/v1/users/{user_id}/personalization`
- `POST /api/v1/report`

### Knowledge bridge endpoints (for Team-2 contracts)
- `POST /retrieve`
- `GET /sources`
- `GET /versions`
- `POST /ingest`
- `GET /knowledge/internal_health`

### Full knowledge-service endpoints (mounted)
Available under `/knowledge/*`, including:
- `/knowledge/health`
- `/knowledge/normalize/*`
- `/knowledge/chunk/*`
- `/knowledge/embed/*`
- `/knowledge/search/*`
- `/knowledge/versions/{doc_id}`
- UI routes under `/knowledge/ui`, `/knowledge/chunk/ui`, `/knowledge/embed/ui`, `/knowledge/search/ui`

## Run

```bash
cd RAG&Agents
pip install -r requirements.txt
uvicorn app.main:app --host 127.0.0.1 --port 8010 --reload
```

Swagger:
- `http://127.0.0.1:8010/docs`

## Environment

Use `.env.example` in this folder.

Key values:
- `LLM_PROVIDER=vertex`
- `VERTEX_PROJECT_ID=project-5d7ffd2c-142d-442b-882`
- `USE_INTERNAL_KNOWLEDGE_SERVICE=true`
- `USE_MOCK_SERVICES=false` (recommended for real downstream integration)
- `KNOWLEDGE_*` variables configure Team-1 paths and GCP settings.

## Data Paths (Knowledge)

Default local paths inside this folder:
- `data/ministries`
- `data/normalized`
- `data/chunks`

## Tests

```bash
cd RAG&Agents
pytest -q tests
```

Current status:
- `33 passed`

## Notes

- Team-1 and Team-2 original docs are preserved under `docs/`.
- Team-1 `crawl4ai` assets were preserved under `knowledge_reference_crawl4ai/` as a full snapshot.
- Original copied baselines are kept (`README-agent.md`, `.env.agent.example`, `.env.knowledge.example`, and `requirements-agent.txt`) for traceability.
