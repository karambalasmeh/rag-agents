# Merge Notes: Team-1 + Team-2

## Scope

Merged only:
- `services/agent-service`
- `services/knowledge-service`

No new cross-team feature work was added for governance/workflow/frontend.

## Key Integration Decisions

1. Keep Team-2 `app/` package as primary runtime package.
2. Copy Team-1 code into `knowledge_app/` and namespace imports (`knowledge_app.*`) to prevent package collisions.
3. Use in-process retrieval adapter (`app/infrastructure/knowledge_integration.py`) so `/api/v1/query` uses Team-1 retrieval logic directly.
4. Preserve Team-1 full API under `/knowledge/*` by mounting the knowledge sub-application.
5. Add root compatibility endpoints for Team-2 contracts (`/retrieve`, `/sources`, `/versions`, `/ingest`).
6. Preserve Team-1 crawler assets by copying `services/knowledge-service/crawl4ai` into `knowledge_reference_crawl4ai/`.

## Conflict Avoidance

- Avoided `app` module collision by namespacing Team-1 package.
- Added `tests/conftest.py` to force local project module resolution and prevent external `app` package shadowing.
- Knowledge settings now use `KNOWLEDGE_` env prefix to avoid collisions with agent env keys (`SERVICE_NAME`, `DEBUG`, etc.).

## Files Added/Changed (Core)

- `app/infrastructure/knowledge_integration.py` (new internal adapter + ingest pipeline)
- `app/api/knowledge_router.py` (new bridge endpoints)
- `app/infrastructure/clients.py` (knowledge client override support)
- `app/infrastructure/bootstrap.py` (inject internal knowledge adapter)
- `app/main.py` (mount knowledge app + include bridge router)
- `knowledge_app/core/config.py` (prefixed env + merged defaults)
- `knowledge_app/main.py` (mount-safe root redirect)
- `tests/integration/test_merged_knowledge_bridge.py` (integration tests)

## Verification

- `python -m compileall app knowledge_app`
- `pytest -q tests`
- Result: `33 passed`
