# Architecture Overview

## API Layer

- `app/api/v1/endpoints/*`
- Thin request/response handling only
- Delegates business logic to container services

## Application Layer

- `app/application/orchestration_service.py`
- Deterministic-first orchestration workflow
- Router, validator, confidence, escalation, classifier, explainer services
- `app/application/reporting.py` for report generation/export (`pdf`/`docx`)

## Domain Layer

- `app/domain/models.py`
- `app/domain/contracts.py`
- Shared request/response types and integration contracts

## Infrastructure Layer

- `app/infrastructure/llm.py`: LLM provider implementations
- `app/infrastructure/clients.py`: resilient HTTP clients + mocks/fallbacks
- `app/infrastructure/persistence/*`: SQLAlchemy models/repository/init
- `app/infrastructure/bootstrap.py`: dependency wiring

## Persistence Highlights

- Core legacy-compatible tables remain (`audit_logs`, `conversation_messages`, `artifacts`, `violations`, `tickets`, `memory_jobs`).
- Normalized integration-ready tables are added:
  - `users`, `user_personalization`
  - `conversations`, `messages`, `conversation_memos`
  - `query_runs`, `query_answers`, `query_artifacts`, `evidence_refs`
  - `workflow_tickets`, `policy_violations`, `user_memory_facts`
