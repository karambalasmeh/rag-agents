# API Contracts

Base path: `/api/v1`

## `POST /query`

Request:

```json
{
  "user_id": "u_123",
  "conversation_id": "c_456",
  "question": "What is the transport policy update?",
  "mode": "fast",
  "output_controls": {
    "include_evidence": false,
    "include_decision_trace": false,
    "include_confidence": false
  }
}
```

Default response (when `output_controls` omitted):

```json
{
  "request_id": "uuid",
  "answer": "..."
}
```

Controlled response (backward-compatible fields available):

- `status`
- `language`
- `citations`
- `confidence`
- `validation`
- `validation_issues`
- `decision_trace`
- `trace`
- `escalation`
- `ministry`

`mode` values:

- `fast`: uses prompt + chat history context.
- `thinking`: uses prompt + history + personalization + memory profile + deeper retrieval.

## `POST /delegate`

Accepts delegation plan and returns acceptance status + plan artifacts.

## `POST /confidence`

Accepts `answer_draft`, citations, and validation signals, returns `score` + `level` + reasons.

## `POST /validate`

Validates answer draft deterministically and returns issues plus recommended actions.

## `POST /explain_decision`

Converts trace/confidence into audit-readable explanation blocks.

## `GET /health`

Service status plus `mock_mode` flag.

## `PUT /users/{user_id}/personalization`

Stores user profile:

```json
{
  "job": "Investor",
  "sector_type": "Private",
  "institution": "Capital Partners",
  "language_pref": "en"
}
```

## `GET /users/{user_id}/personalization`

Returns current profile for personalization-aware responses.

## `POST /report`

Generates downloadable report (`pdf` or `docx`):

```json
{
  "user_id": "u_123",
  "conversation_id": "c_456",
  "question": "Prepare a full policy report on labour market reform",
  "format": "pdf",
  "mode": "thinking",
  "max_chunks": 12,
  "include_evidence_table": true
}
```

Response is a streamed file attachment.

Headers:

- for `format=pdf`: `Content-Type: application/pdf`
- for `format=docx`: `Content-Type: application/vnd.openxmlformats-officedocument.wordprocessingml.document`
