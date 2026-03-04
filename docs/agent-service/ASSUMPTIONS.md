# Assumptions

1. Knowledge-service currently supports `/retrieve` with chunks and optional metadata, but source filtering is not enforced yet.
2. Governance `guardrail_check` schema may vary; agent-service normalizes either `allowed/blocked` or legacy `passed`.
3. Workflow lifecycle beyond ticket creation is owned by Team-4; agent-service stores created ticket snapshot and optional status.
4. Persistence uses SQLAlchemy `create_all` for now (no Alembic migration chain yet). This is intentionally minimal for fast integration.
5. Default deployment mode is mock-safe (`USE_MOCK_SERVICES=true`) to avoid blocking on external teams.
6. Answer-only default mode applies when `output_controls` is omitted. Explicit controls preserve backward-compatible response fields.
7. Legal questions rely on available chunk metadata (`is_latest`, date fields) when present; if metadata is partial, latest-law guidance is best-effort.
8. Report export uses in-process generators (`reportlab` / `python-docx`) and streams files directly from API.
9. If optional export libraries are unavailable at runtime, built-in fallback generators still produce valid `pdf`/`docx` output to avoid user-facing export failures.

## TODO Hooks

- Replace SQLAlchemy `create_all` with Alembic migration workflow.
- Add richer conflict detection using evidence versions metadata when Team-1 finalizes version contract.
- Add asynchronous queue worker for memory summarization and audit fan-out.
- Add workflow status polling endpoint integration once Team-4 contract is finalized.
