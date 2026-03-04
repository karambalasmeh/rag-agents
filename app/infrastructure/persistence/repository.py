from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import re
from typing import Any

from sqlalchemy import desc, select

from app.infrastructure.persistence.database import session_scope
from app.infrastructure.persistence.models import (
    ArtifactORM,
    AuditLogORM,
    ConversationMemoORM,
    ConversationMessageORM,
    ConversationORM,
    EvidenceRefORM,
    MemoryJobORM,
    MessageORM,
    PolicyViolationORM,
    QueryAnswerORM,
    QueryArtifactORM,
    QueryRunORM,
    TicketORM,
    UserMemoryFactORM,
    UserORM,
    UserPersonalizationORM,
    ViolationORM,
    WorkflowTicketORM,
)


@dataclass
class PersistencePayload:
    request_id: str
    user_id: str
    conversation_id: str
    route: str
    latency_ms: int
    result: str
    policy_flags: dict[str, Any] = field(default_factory=dict)
    question: str = ""
    answer: str = ""
    language: str = "en"
    decision_trace: list[dict[str, Any]] = field(default_factory=list)
    confidence: dict[str, Any] = field(default_factory=dict)
    citations: list[dict[str, Any]] = field(default_factory=list)
    evidence_refs: list[dict[str, Any]] = field(default_factory=list)
    validation_issues: list[dict[str, Any]] = field(default_factory=list)
    explanation: dict[str, Any] = field(default_factory=dict)
    ticket: dict[str, Any] | None = None
    fallback_used: bool = False
    mode: str = "fast"
    output_controls: dict[str, Any] = field(default_factory=dict)


@dataclass
class PersonalizationRecord:
    user_id: str
    job: str | None = None
    sector_type: str | None = None
    institution: str | None = None
    language_pref: str | None = None
    updated_at: datetime | None = None


class PersistenceRepository:
    def increment_violation(
        self,
        user_id: str,
        reason: str,
        request_id: str | None = None,
        blocked: bool = False,
    ) -> int:
        with session_scope() as session:
            self._ensure_user(session, user_id)
            record = session.get(ViolationORM, user_id)
            now = datetime.now(timezone.utc)
            if record is None:
                record = ViolationORM(user_id=user_id, count=1, reason=reason, last_violation_at=now)
                session.add(record)
                current_count = 1
            else:
                record.count += 1
                record.reason = reason
                record.last_violation_at = now
                current_count = int(record.count)

            session.add(
                PolicyViolationORM(
                    user_id=user_id,
                    request_id=request_id,
                    reason=reason,
                    category=_derive_violation_category(reason),
                    blocked=blocked,
                )
            )
            return current_count

    def get_violation_count(self, user_id: str) -> int:
        with session_scope() as session:
            record = session.get(ViolationORM, user_id)
            return int(record.count) if record else 0

    def upsert_personalization(
        self,
        *,
        user_id: str,
        job: str,
        sector_type: str,
        institution: str,
        language_pref: str | None = None,
    ) -> PersonalizationRecord:
        with session_scope() as session:
            self._ensure_user(session, user_id)
            now = datetime.now(timezone.utc)
            record = session.get(UserPersonalizationORM, user_id)
            if record is None:
                record = UserPersonalizationORM(
                    user_id=user_id,
                    job=job,
                    sector_type=sector_type,
                    institution=institution,
                    language_pref=language_pref,
                    updated_at=now,
                )
                session.add(record)
            else:
                record.job = job
                record.sector_type = sector_type
                record.institution = institution
                record.language_pref = language_pref
                record.updated_at = now
            return PersonalizationRecord(
                user_id=record.user_id,
                job=record.job,
                sector_type=record.sector_type,
                institution=record.institution,
                language_pref=record.language_pref,
                updated_at=record.updated_at,
            )

    def get_personalization(self, user_id: str) -> PersonalizationRecord:
        with session_scope() as session:
            record = session.get(UserPersonalizationORM, user_id)
            if record is None:
                return PersonalizationRecord(user_id=user_id)
            return PersonalizationRecord(
                user_id=record.user_id,
                job=record.job,
                sector_type=record.sector_type,
                institution=record.institution,
                language_pref=record.language_pref,
                updated_at=record.updated_at,
            )

    def get_recent_messages(self, conversation_id: str, limit: int = 8) -> list[dict[str, Any]]:
        with session_scope() as session:
            stmt = (
                select(MessageORM)
                .where(MessageORM.conversation_id == conversation_id)
                .order_by(desc(MessageORM.created_at))
                .limit(limit)
            )
            rows = session.execute(stmt).scalars().all()
            if rows:
                rows.reverse()
                return [
                    {
                        "role": row.role,
                        "content": row.content,
                        "language": row.language,
                        "created_at": row.created_at.isoformat(),
                    }
                    for row in rows
                ]

            legacy_stmt = (
                select(ConversationMessageORM)
                .where(ConversationMessageORM.conversation_id == conversation_id)
                .order_by(desc(ConversationMessageORM.created_at))
                .limit(limit)
            )
            legacy_rows = session.execute(legacy_stmt).scalars().all()
            legacy_rows.reverse()
            history: list[dict[str, Any]] = []
            for row in legacy_rows:
                history.append(
                    {
                        "role": "user",
                        "content": row.question,
                        "language": row.language,
                        "created_at": row.created_at.isoformat(),
                    }
                )
                history.append(
                    {
                        "role": "assistant",
                        "content": row.answer,
                        "language": row.language,
                        "created_at": row.created_at.isoformat(),
                    }
                )
            return history[-limit:]

    def get_latest_memo(self, conversation_id: str) -> dict[str, Any] | None:
        with session_scope() as session:
            stmt = (
                select(ConversationMemoORM)
                .where(ConversationMemoORM.conversation_id == conversation_id)
                .order_by(desc(ConversationMemoORM.created_at))
                .limit(1)
            )
            row = session.execute(stmt).scalars().first()
            if row is None:
                return None
            return {
                "summary_short": row.summary_short,
                "summary_structured_json": row.summary_structured_json,
                "created_at": row.created_at.isoformat(),
            }

    def get_user_memory_profile(self, user_id: str, limit: int = 12) -> list[dict[str, Any]]:
        with session_scope() as session:
            stmt = (
                select(UserMemoryFactORM)
                .where(UserMemoryFactORM.user_id == user_id)
                .order_by(desc(UserMemoryFactORM.created_at))
                .limit(limit)
            )
            rows = session.execute(stmt).scalars().all()
            return [
                {
                    "fact_type": row.fact_type,
                    "fact_value": row.fact_value,
                    "confidence": row.confidence,
                    "created_at": row.created_at.isoformat(),
                }
                for row in rows
            ]

    def persist_query(self, payload: PersistencePayload) -> None:
        with session_scope() as session:
            self._ensure_user(session, payload.user_id)
            self._ensure_conversation(session, payload.conversation_id, payload.user_id)
            session.merge(
                AuditLogORM(
                    request_id=payload.request_id,
                    user_id=payload.user_id,
                    route=payload.route,
                    latency_ms=payload.latency_ms,
                    result=payload.result,
                    policy_flags=payload.policy_flags,
                    fallback_used=payload.fallback_used,
                )
            )
            session.add(
                ConversationMessageORM(
                    conversation_id=payload.conversation_id,
                    user_id=payload.user_id,
                    request_id=payload.request_id,
                    question=payload.question,
                    answer=payload.answer,
                    language=payload.language,
                )
            )
            session.add(
                ArtifactORM(
                    request_id=payload.request_id,
                    decision_trace=payload.decision_trace,
                    confidence=payload.confidence,
                    citations=payload.citations,
                    evidence_refs=payload.evidence_refs,
                    validation_issues=payload.validation_issues,
                    explanation=payload.explanation,
                )
            )

            ministry_name = "unknown"
            ministry_id = ""
            if payload.ticket:
                ministry_name = str(payload.ticket.get("ministry_name") or payload.ticket.get("ministry") or "unknown")
                ministry_id = str(payload.ticket.get("ministry_id") or "")
                session.add(
                    TicketORM(
                        request_id=payload.request_id,
                        ticket_id=str(payload.ticket.get("ticket_id") or ""),
                        status=str(payload.ticket.get("status") or "open"),
                        ministry=ministry_name,
                        payload_snapshot=payload.ticket,
                    )
                )
                session.add(
                    WorkflowTicketORM(
                        request_id=payload.request_id,
                        ticket_id=str(payload.ticket.get("ticket_id") or ""),
                        status=str(payload.ticket.get("status") or "open"),
                        ministry_id=ministry_id,
                        ministry_name=ministry_name,
                        payload_snapshot_json=payload.ticket,
                    )
                )

            status = "needs_escalation" if payload.result == "escalated" else payload.result
            session.merge(
                QueryRunORM(
                    request_id=payload.request_id,
                    user_id=payload.user_id,
                    conversation_id=payload.conversation_id,
                    question=payload.question,
                    detected_language=payload.language,
                    mode=payload.mode,
                    status=status,
                    latency_ms=payload.latency_ms,
                )
            )
            session.merge(
                QueryAnswerORM(
                    request_id=payload.request_id,
                    answer_text=payload.answer,
                    answer_language=payload.language,
                )
            )
            session.add(
                QueryArtifactORM(
                    request_id=payload.request_id,
                    decision_trace_json=payload.decision_trace,
                    confidence_json=payload.confidence,
                    validation_issues_json=payload.validation_issues,
                    output_controls_json=payload.output_controls,
                )
            )

            for citation in payload.citations:
                session.add(
                    EvidenceRefORM(
                        request_id=payload.request_id,
                        source_id=str(citation.get("source_id") or ""),
                        chunk_id=str(citation.get("chunk_id") or ""),
                        relevance_score=float(citation.get("relevance_score", 0.0)),
                        snippet=str(citation.get("text") or "")[:400],
                        metadata_json=dict(citation.get("metadata") or {}),
                    )
                )
            for evidence in payload.evidence_refs:
                session.add(
                    EvidenceRefORM(
                        request_id=payload.request_id,
                        source_id=str(evidence.get("source_id") or ""),
                        chunk_id=str(evidence.get("chunk_id") or ""),
                        relevance_score=float(evidence.get("relevance_score", 0.0)),
                        snippet=str(evidence.get("text") or evidence.get("snippet") or "")[:400],
                        metadata_json=dict(evidence.get("metadata") or {}),
                    )
                )

            now = datetime.now(timezone.utc)
            conversation = session.get(ConversationORM, payload.conversation_id)
            if conversation is not None:
                conversation.last_message_at = now

            user_message = MessageORM(
                conversation_id=payload.conversation_id,
                request_id=payload.request_id,
                role="user",
                content=payload.question,
                language=payload.language,
                metadata_json={"mode": payload.mode},
            )
            assistant_message = MessageORM(
                conversation_id=payload.conversation_id,
                request_id=payload.request_id,
                role="assistant",
                content=payload.answer,
                language=payload.language,
                metadata_json={
                    "confidence": payload.confidence,
                    "citations_count": len(payload.citations),
                },
            )
            session.add(user_message)
            session.add(assistant_message)

            summary = _build_summary(payload.question, payload.answer)
            session.add(
                ConversationMemoORM(
                    conversation_id=payload.conversation_id,
                    user_id=payload.user_id,
                    summary_short=summary,
                    summary_structured_json={
                        "question": payload.question[:500],
                        "answer": payload.answer[:900],
                        "mode": payload.mode,
                        "language": payload.language,
                    },
                )
            )

            session.add(
                MemoryJobORM(
                    request_id=payload.request_id,
                    user_id=payload.user_id,
                    conversation_id=payload.conversation_id,
                    summary=summary,
                    preferences=_extract_preferences(payload.question, payload.answer),
                )
            )

            for fact in _extract_memory_facts(payload.question, payload.answer):
                session.add(
                    UserMemoryFactORM(
                        user_id=payload.user_id,
                        conversation_id=payload.conversation_id,
                        source_request_id=payload.request_id,
                        fact_type=fact["fact_type"],
                        fact_value=fact["fact_value"],
                        confidence=fact["confidence"],
                    )
                )

    @staticmethod
    def _ensure_user(session, user_id: str) -> None:
        if session.get(UserORM, user_id):
            return
        session.add(UserORM(user_id=user_id))

    @staticmethod
    def _ensure_conversation(session, conversation_id: str, user_id: str) -> None:
        conversation = session.get(ConversationORM, conversation_id)
        if conversation is not None:
            if conversation.user_id != user_id:
                conversation.user_id = user_id
            return
        session.add(ConversationORM(conversation_id=conversation_id, user_id=user_id))


def _build_summary(question: str, answer: str) -> str:
    q = (question or "").strip()
    a = (answer or "").strip()
    if not q and not a:
        return "Empty exchange."
    return f"Q: {q[:280]} | A: {a[:280]}"


def _extract_preferences(question: str, answer: str) -> dict[str, Any]:
    lowered = f"{question or ''} {answer or ''}".lower()
    preferences: dict[str, Any] = {}
    if "brief" in lowered or "short" in lowered:
        preferences["response_style"] = "brief"
    if "detailed" in lowered:
        preferences["response_style"] = "detailed"
    if "arabic" in lowered:
        preferences["language_preference"] = "ar"
    if "english" in lowered:
        preferences["language_preference"] = "en"
    return preferences


def _extract_memory_facts(question: str, answer: str) -> list[dict[str, Any]]:
    text = f"{question or ''}\n{answer or ''}"
    lowered = text.lower()
    facts: list[dict[str, Any]] = []

    patterns = (
        ("job", r"(?:i work as|my job is|i am a|i'm a)\s+([a-z][a-z0-9\-\s]{2,80})"),
        ("study", r"(?:i study|i studied|my major is)\s+([a-z][a-z0-9\-\s]{2,80})"),
        ("location", r"(?:i live in|my city is|i am from)\s+([a-z][a-z0-9\-\s]{2,80})"),
        ("interest", r"(?:i am interested in|my interests? include|i care about)\s+([a-z][a-z0-9\-\s,]{2,120})"),
    )
    for fact_type, pattern in patterns:
        for match in re.finditer(pattern, lowered):
            value = _clean_fact_value(match.group(1))
            if value:
                facts.append({"fact_type": fact_type, "fact_value": value, "confidence": 0.72})

    unique: dict[tuple[str, str], dict[str, Any]] = {}
    for fact in facts:
        unique[(fact["fact_type"], fact["fact_value"])] = fact
    return list(unique.values())


def _clean_fact_value(value: str) -> str:
    cleaned = (value or "").strip(" .,:;!?")
    cleaned = re.sub(r"\s+", " ", cleaned)
    return cleaned[:200]


def _derive_violation_category(reason: str) -> str:
    lowered = (reason or "").lower()
    if "weapon" in lowered:
        return "weapons"
    if "sexual" in lowered:
        return "sexual"
    return "policy"

