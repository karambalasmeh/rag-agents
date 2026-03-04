# Database Schema (Integration-Ready)

This service keeps legacy tables for backward compatibility and adds normalized tables for cross-team integration.

## Normalized tables

1. `users`
   - `user_id` (PK)
   - `external_ref`
   - `is_active`
   - `created_at`
   - `updated_at`
2. `user_personalization`
   - `user_id` (PK/FK -> `users.user_id`)
   - `job`
   - `sector_type`
   - `institution`
   - `language_pref`
   - `updated_at`
3. `conversations`
   - `conversation_id` (PK)
   - `user_id` (FK -> `users.user_id`)
   - `title`
   - `status`
   - `started_at`
   - `last_message_at`
4. `messages`
   - `message_id` (PK)
   - `conversation_id` (FK -> `conversations.conversation_id`)
   - `request_id`
   - `role`
   - `content`
   - `language`
   - `metadata_json`
   - `created_at`
5. `conversation_memos`
   - `memo_id` (PK)
   - `conversation_id` (FK)
   - `user_id` (FK)
   - `summary_short`
   - `summary_structured_json`
   - `from_message_id`
   - `to_message_id`
   - `created_at`
6. `query_runs`
   - `request_id` (PK)
   - `user_id` (FK)
   - `conversation_id` (FK)
   - `question`
   - `detected_language`
   - `mode`
   - `status`
   - `latency_ms`
   - `created_at`
7. `query_answers`
   - `request_id` (PK/FK -> `query_runs.request_id`)
   - `answer_text`
   - `answer_language`
   - `created_at`
8. `query_artifacts`
   - `artifact_id` (PK)
   - `request_id` (FK)
   - `decision_trace_json`
   - `confidence_json`
   - `validation_issues_json`
   - `output_controls_json`
   - `created_at`
9. `evidence_refs`
   - `id` (PK)
   - `request_id` (FK)
   - `source_id`
   - `chunk_id`
   - `relevance_score`
   - `snippet`
   - `metadata_json`
10. `workflow_tickets`
   - `id` (PK)
   - `request_id` (FK)
   - `ticket_id`
   - `status`
   - `ministry_id`
   - `ministry_name`
   - `payload_snapshot_json`
   - `created_at`
   - `updated_at`
11. `policy_violations`
   - `id` (PK)
   - `user_id` (FK)
   - `request_id`
   - `reason`
   - `category`
   - `blocked`
   - `created_at`
12. `user_memory_facts`
   - `id` (PK)
   - `user_id` (FK)
   - `conversation_id` (FK)
   - `source_request_id`
   - `fact_type`
   - `fact_value`
   - `confidence`
   - `created_at`

## Legacy-compatible tables still written

- `audit_logs`
- `conversation_messages`
- `artifacts`
- `violations`
- `tickets`
- `memory_jobs`
