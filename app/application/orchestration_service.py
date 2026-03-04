from __future__ import annotations

import asyncio
import logging
import re
import time
import uuid
from dataclasses import dataclass
from datetime import datetime

from app.application.language import detect_language, language_instruction
from app.application.router import RouteDecision, Router
from app.core.config import settings
from app.domain.contracts import AuditLogRequest, GuardrailCheckRequest, KnowledgeChunk, TicketCreateRequest
from app.domain.models import (
    Citation,
    Confidence,
    DecisionTraceStep,
    Escalation,
    EscalationTicket,
    MinistryClassification,
    OutputLanguage,
    QueryRequest,
    QueryResponse,
    Validation,
    ValidationIssue,
)
from app.infrastructure.clients import IntegrationClients
from app.infrastructure.llm import LLMProvider
from app.infrastructure.persistence.repository import PersistencePayload, PersistenceRepository

logger = logging.getLogger(__name__)

PROHIBITED_KEYWORDS = {
    "weapons": ("weapon", "explosive", "gun", "bomb", "سلاح", "متفجر"),
    "sexual": ("porn", "sexual", "explicit", "اباحي", "إباحي"),
}


@dataclass
class QueryExecution:
    response: QueryResponse
    persistence_payload: PersistencePayload


@dataclass
class _CachedAnswer:
    answer: str
    language: OutputLanguage
    created_at: float


class OrchestrationService:
    def __init__(
        self,
        *,
        llm: LLMProvider,
        integrations: IntegrationClients,
        repository: PersistenceRepository,
        router: Router,
        validator,
        confidence_scorer,
        escalation_engine,
        ministry_classifier,
    ) -> None:
        self.llm = llm
        self.integrations = integrations
        self.repository = repository
        self.router = router
        self.validator = validator
        self.confidence_scorer = confidence_scorer
        self.escalation_engine = escalation_engine
        self.ministry_classifier = ministry_classifier
        self._response_cache: dict[str, _CachedAnswer] = {}

    async def execute_query(self, req: QueryRequest) -> QueryExecution:
        started = time.perf_counter()
        request_id = str(uuid.uuid4())
        trace: list[DecisionTraceStep] = []
        fallback_used = False

        trace.append(self._trace("request_received", "OrchestrationService", "Accepted query request."))

        language: OutputLanguage = req.language if req.language in {"ar", "en"} else detect_language(req.question)
        user_id = req.user_id or "anonymous"
        conversation_id = req.conversation_id or "default"

        local_violation_reason = self._local_guardrail_violation(req.question)
        if local_violation_reason:
            current_count = self.repository.increment_violation(
                user_id,
                local_violation_reason,
                request_id=request_id,
                blocked=False,
            )
            trace.append(
                self._trace(
                    "local_guardrail",
                    "Guardrail",
                    f"Local guardrail matched `{local_violation_reason}` (count={current_count}).",
                )
            )
            if current_count >= settings.BLOCK_VIOLATION_THRESHOLD:
                response = self._refusal_response(
                    request_id=request_id,
                    language=language,
                    trace=trace,
                    reason="repeated_prohibited_content",
                )
                payload = self._build_payload(
                    req=req,
                    response=response,
                    trace=trace,
                    started=started,
                    result="blocked",
                    fallback_used=fallback_used,
                    policy_flags={"local_violation": local_violation_reason, "repeat_violations": True},
                )
                return QueryExecution(response=response, persistence_payload=payload)

        guardrail_result = await self.integrations.guardrail_check(
            GuardrailCheckRequest(content=req.question, check_types=req.check_types)
        )
        fallback_used = fallback_used or guardrail_result.used_fallback
        governance = guardrail_result.data
        trace.append(self._trace("governance_check", "GovernanceClient", "Guardrail check completed."))
        if governance.blocked or not governance.allowed:
            current_count = self.repository.increment_violation(
                user_id,
                ",".join(governance.violations or ["blocked"]),
                request_id=request_id,
                blocked=True,
            )
            response = self._refusal_response(
                request_id=request_id,
                language=language,
                trace=trace,
                reason="governance_block",
            )
            payload = self._build_payload(
                req=req,
                response=response,
                trace=trace,
                started=started,
                result="blocked",
                fallback_used=fallback_used,
                policy_flags={"governance_block": True, "violations": governance.violations, "count": current_count},
            )
            return QueryExecution(response=response, persistence_payload=payload)

        history = []
        if hasattr(self.repository, "get_recent_messages"):
            history = self.repository.get_recent_messages(conversation_id, limit=settings.HISTORY_LOOKBACK_MESSAGES)
        history_context = self._format_history(history)
        if history:
            trace.append(self._trace("history", "PersistenceRepository", f"Loaded {len(history)} message(s)."))

        personalization = None
        memory_profile: list[dict] = []
        memo = None
        if req.mode == "thinking":
            if hasattr(self.repository, "get_personalization"):
                personalization = self.repository.get_personalization(user_id)
            if hasattr(self.repository, "get_user_memory_profile"):
                memory_profile = self.repository.get_user_memory_profile(user_id, limit=10)
            if hasattr(self.repository, "get_latest_memo"):
                memo = self.repository.get_latest_memo(conversation_id)
            trace.append(
                self._trace(
                    "memory_profile",
                    "PersistenceRepository",
                    f"personalization={'yes' if personalization.job else 'no'}, memory_facts={len(memory_profile)}",
                )
            )

        cached_response = self._try_cache_hit(req=req, request_id=request_id, language=language, trace=trace)
        if cached_response is not None:
            payload = self._build_payload(
                req=req,
                response=cached_response,
                trace=trace,
                started=started,
                result="ok",
                fallback_used=fallback_used,
                policy_flags={"cache_hit": True, "mode": req.mode},
            )
            return QueryExecution(response=cached_response, persistence_payload=payload)

        route = self.router.route(req)
        trace.append(
            self._trace(
                "routing",
                "Router",
                f"intent={route.intent}, topic={route.topic}, complexity={route.complexity}, legal={route.legal_query}",
            )
        )

        evidence: list[KnowledgeChunk] = []
        missing_evidence = False
        requested_article = self._extract_requested_article(req.question)
        evidence_quality = {
            "quality": "unknown",
            "query_term_coverage": 1.0,
            "avg_relevance": 0.0,
            "dropped_chunks": 0,
            "noisy_kept_chunks": 0,
        }
        if self._should_retrieve(req, route):
            top_k = req.max_chunks if req.mode == "fast" else max(req.max_chunks, 8)
            retrieval = await self.integrations.retrieve(req.question, top_k)
            fallback_used = fallback_used or retrieval.used_fallback
            evidence = retrieval.data.chunks
            trace.append(
                self._trace(
                    "retrieval",
                    "KnowledgeClient",
                    f"Retrieved {len(evidence)} chunk(s).",
                    {"fallback": retrieval.used_fallback, "mode": req.mode},
                )
            )
            if evidence:
                original_count = len(evidence)
                evidence, evidence_quality = self._rank_and_filter_evidence(
                    question=req.question,
                    chunks=evidence,
                    language=language,
                    max_chunks=top_k,
                )
                trace.append(
                    self._trace(
                        "evidence_filter",
                        "OrchestrationService",
                        f"Kept {len(evidence)}/{original_count} chunk(s); quality={evidence_quality['quality']}.",
                        {
                            "coverage": evidence_quality["query_term_coverage"],
                            "avg_relevance": evidence_quality["avg_relevance"],
                            "dropped": evidence_quality["dropped_chunks"],
                            "noisy_kept": evidence_quality["noisy_kept_chunks"],
                        },
                    )
                )
            if req.require_evidence and (not evidence or evidence_quality["quality"] == "poor"):
                missing_evidence = True

        if route.legal_query and requested_article is not None:
            evidence, article_augmented = await self._augment_article_evidence(
                question=req.question,
                article_number=requested_article,
                evidence=evidence,
                top_k=max(req.max_chunks, 14),
            )
            if article_augmented:
                evidence, evidence_quality = self._rank_and_filter_evidence(
                    question=req.question,
                    chunks=evidence,
                    language=language,
                    max_chunks=max(req.max_chunks, 14),
                )
                trace.append(
                    self._trace(
                        "article_retrieval",
                        "KnowledgeClient",
                        f"Augmented evidence for article {requested_article}; chunks={len(evidence)}; quality={evidence_quality['quality']}.",
                    )
                )

        legal_context = self._build_legal_context(evidence, route.legal_query)
        evidence_summary = self._summarize_evidence(evidence)
        personalization_text = self._format_personalization(personalization)
        memory_text = self._format_memory(memory_profile, memo)
        answer = None
        if route.legal_query and requested_article is not None:
            answer = self._direct_article_answer(
                article_number=requested_article,
                evidence=evidence,
                language=language,
            )
            if answer:
                trace.append(
                    self._trace(
                        "article_resolution",
                        "OrchestrationService",
                        f"Constructed direct answer for article {requested_article}.",
                    )
                )

        if not answer:
            drafts = await self._run_specialists(
                req.question,
                route,
                language,
                evidence_summary,
                history_context=history_context,
                mode=req.mode,
                personalization_context=personalization_text,
                memory_context=memory_text,
                legal_instruction=str(legal_context["instruction"]),
                require_evidence=req.require_evidence or req.output_controls.include_evidence,
                requested_article=requested_article,
            )
            answer = await self._merge_drafts(
                req.question,
                route,
                language,
                drafts,
                evidence_summary,
                history_context=history_context,
                mode=req.mode,
                legal_instruction=str(legal_context["instruction"]),
            )
        answer = self._ensure_legal_disclosure(
            answer=answer,
            language=language,
            legal_query=route.legal_query,
            has_old_versions=bool(legal_context["has_old_versions"]),
        )

        citations = self._build_citations(evidence)
        validation_issues = self.validator.validate(
            answer=answer,
            expected_language=language,
            citations=citations,
            include_evidence=req.output_controls.include_evidence or req.require_evidence,
            evidence_chunks=evidence,
        )
        repair_attempts = 0
        max_repairs = max(1, settings.MAX_REPAIR_ATTEMPTS)
        while validation_issues and repair_attempts < max_repairs:
            repair_attempts += 1
            answer = await self._repair_answer(
                answer=answer,
                issues=validation_issues,
                language=language,
                evidence_summary=evidence_summary,
                history_context=history_context,
                legal_instruction=str(legal_context["instruction"]),
            )
            answer = self._ensure_legal_disclosure(
                answer=answer,
                language=language,
                legal_query=route.legal_query,
                has_old_versions=bool(legal_context["has_old_versions"]),
            )
            validation_issues = self.validator.validate(
                answer=answer,
                expected_language=language,
                citations=citations,
                include_evidence=req.output_controls.include_evidence or req.require_evidence,
                evidence_chunks=evidence,
            )
        evidence_quality_issue = self._evidence_quality_issue(
            require_evidence=req.require_evidence or req.output_controls.include_evidence,
            metrics=evidence_quality,
            citations=citations,
        )
        if evidence_quality_issue and all(
            issue.type != evidence_quality_issue.type for issue in validation_issues
        ):
            validation_issues.append(evidence_quality_issue)
        if requested_article is not None and not self._answer_mentions_article(answer, requested_article):
            validation_issues.append(
                ValidationIssue(
                    type="article_not_resolved",
                    severity="high",
                    details=f"Requested article {requested_article} was not explicitly resolved in the answer.",
                )
            )
        trace.append(self._trace("validation", "Validator", f"Validation issues={len(validation_issues)}."))

        validation = Validation(passed=not validation_issues, issues=validation_issues)
        confidence: Confidence = self.confidence_scorer.score(
            answer=answer,
            citations=citations,
            validation_issues=validation_issues,
            signals={
                "repair_attempts": repair_attempts,
                "missing_evidence": missing_evidence,
                "complexity": route.complexity,
                "mode": req.mode,
                "legal_query": route.legal_query,
                "evidence_quality": evidence_quality["quality"],
                "query_term_coverage": evidence_quality["query_term_coverage"],
                "avg_relevance": evidence_quality["avg_relevance"],
                "dropped_chunks": evidence_quality["dropped_chunks"],
                "noisy_kept_chunks": evidence_quality["noisy_kept_chunks"],
            },
        )
        trace.append(self._trace("confidence", "ConfidenceScorer", f"score={confidence.score:.2f}"))

        escalation: Escalation = self.escalation_engine.evaluate(
            confidence=confidence,
            validation_issues=validation_issues,
            signals={
                "repeat_violations": self.repository.get_violation_count(user_id) >= settings.BLOCK_VIOLATION_THRESHOLD,
                "evidence_missing_when_required": missing_evidence,
                "policy_uncertainty": route.topic == "general" and route.complexity == "high",
                "legal_conflict": bool(legal_context["conflict_found"]),
            },
        )
        ministry: MinistryClassification | None = None
        ticket_payload: dict | None = None
        if escalation.triggered:
            ministry = await self.ministry_classifier.classify(req.question, language)
            ticket_result = await self.integrations.create_ticket(
                TicketCreateRequest(
                    title=f"Escalation for request {request_id}",
                    description=req.question,
                    ministry=ministry.model_dump(),
                    payload={
                        "request_id": request_id,
                        "question": req.question,
                        "confidence_reasons": confidence.reasons,
                        "validation_issues": [issue.model_dump() for issue in validation_issues],
                        "evidence_pack": [chunk.model_dump() for chunk in evidence],
                        "decision_trace": [step.model_dump() for step in trace],
                        "user_context": {
                            "user_id": user_id,
                            "conversation_id": conversation_id,
                            "mode": req.mode,
                        },
                    },
                )
            )
            fallback_used = fallback_used or ticket_result.used_fallback
            ticket = ticket_result.data
            escalation.ticket = EscalationTicket(ticket_id=ticket.ticket_id, status=ticket.status)
            trace.append(self._trace("ticket", "WorkflowClient", f"ticket={ticket.ticket_id}"))
            ticket_payload = {
                "ticket_id": ticket.ticket_id,
                "status": ticket.status,
                "ministry_id": ministry.ministry_id,
                "ministry_name": ministry.ministry_name,
                "payload": {
                    "confidence_reasons": confidence.reasons,
                    "validation_issues": [issue.model_dump() for issue in validation_issues],
                    "evidence_pack": [chunk.model_dump() for chunk in evidence],
                    "decision_trace": [step.model_dump() for step in trace],
                },
            }

        answer_only_mode = (
            "output_controls" not in req.model_fields_set
            and not req.output_controls.include_evidence
            and not req.output_controls.include_decision_trace
            and not req.output_controls.include_confidence
            and not req.output_controls.include_validation_report
        )

        citations_output = None
        trace_output = None
        confidence_output = None
        validation_output = None
        validation_issues_output = None
        escalation_output = None
        status_output = None
        language_output = None

        if not answer_only_mode:
            citations_output = citations if req.output_controls.include_evidence else []
            trace_output = trace if req.output_controls.include_decision_trace else []
            confidence_output = confidence if req.output_controls.include_confidence else None
            validation_output = validation if req.output_controls.include_validation_report else None
            validation_issues_output = validation_issues if req.output_controls.include_validation_report else []
            escalation_output = escalation
            status_output = "needs_escalation" if escalation.triggered else "success"
            language_output = language

        response = QueryResponse(
            request_id=request_id,
            answer=answer,
            status=status_output,
            language=language_output,
            citations=citations_output,
            confidence=confidence_output,
            validation=validation_output,
            validation_issues=validation_issues_output,
            decision_trace=trace_output,
            trace=trace_output,
            escalation=escalation_output,
            ministry=ministry if not answer_only_mode else None,
        )

        payload = self._build_payload(
            req=req,
            response=response,
            trace=trace,
            started=started,
            result="escalated" if escalation.triggered else "ok",
            fallback_used=fallback_used,
            policy_flags={
                "local_violation": bool(local_violation_reason),
                "missing_evidence": missing_evidence,
                "governance_fallback": guardrail_result.used_fallback,
                "mode": req.mode,
                "legal_query": route.legal_query,
            },
            ticket_payload=ticket_payload,
            citations=[citation.model_dump() for citation in citations],
            evidence=[chunk.model_dump() for chunk in evidence],
            confidence=confidence.model_dump(),
            validation_issues=[issue.model_dump() for issue in validation_issues],
        )
        await self.integrations.send_audit(
            AuditLogRequest(
                request_id=request_id,
                event="query_processed",
                payload={
                    "result": payload.result,
                    "latency_ms": payload.latency_ms,
                    "fallback_used": payload.fallback_used,
                    "mode": req.mode,
                },
            )
        )
        if self._is_cache_eligible(req):
            self._response_cache[self._cache_key(req)] = _CachedAnswer(
                answer=answer,
                language=language,
                created_at=time.time(),
            )
        return QueryExecution(response=response, persistence_payload=payload)

    async def persist_execution(self, payload: PersistencePayload) -> None:
        try:
            self.repository.persist_query(payload)
        except Exception as exc:
            logger.exception("Background persistence failed: %s", exc)

    async def _run_specialists(
        self,
        question: str,
        route: RouteDecision,
        language: OutputLanguage,
        evidence_summary: str,
        *,
        history_context: str,
        mode: str,
        personalization_context: str,
        memory_context: str,
        legal_instruction: str,
        require_evidence: bool,
        requested_article: int | None,
    ) -> list[str]:
        prompt_template = (
            "Question: {question}\n"
            "Intent: {intent}\n"
            "Topic: {topic}\n"
            "Mode: {mode}\n"
            "History context:\n{history}\n"
            "Personalization context:\n{personalization}\n"
            "Memory context:\n{memory}\n"
            "Evidence summary:\n{evidence}\n"
            "Legal handling:\n{legal_instruction}\n"
            "Provide a complete policy answer grounded in evidence. "
            "Do not truncate key details."
        )
        if mode == "fast":
            prompt_template = (
                "Question: {question}\n"
                "Intent: {intent}\n"
                "Topic: {topic}\n"
                "Mode: {mode}\n"
                "History context:\n{history}\n"
                "Evidence summary:\n{evidence}\n"
                "Legal handling:\n{legal_instruction}\n"
                "Return a direct but complete answer grounded only in evidence. "
                "If the user asks for a specific article number, provide the full available article text and avoid summaries."
            )
        system = (
            "You are a specialist policy agent. "
            f"{language_instruction(language)} "
            "If mode is thinking, reason deeply internally but return only final answer text."
        )
        prompts = [
            prompt_template.format(
                question=question,
                intent=route.intent,
                topic=route.topic,
                mode=mode,
                history=history_context or "No prior conversation.",
                personalization=personalization_context or "No personalization profile.",
                memory=memory_context or "No memory profile.",
                evidence=evidence_summary or "No evidence provided.",
                legal_instruction=legal_instruction or "Standard policy handling.",
            )
            + (
                f"\nEvidence requirement: {'required' if require_evidence else 'optional'}."
                f"\nRequested article: {requested_article if requested_article is not None else 'none'}."
            )
            + f"\nSpecialist role: {specialist}"
            for specialist in route.specialists
        ]
        max_tokens = 1100 if (route.legal_query or require_evidence) else 700
        if len(prompts) == 1:
            return [
                await self.llm.generate(
                    system_prompt=system,
                    user_prompt=prompts[0],
                    temperature=0.15,
                    max_tokens=max_tokens,
                )
            ]
        return await asyncio.gather(
            *[
                self.llm.generate(
                    system_prompt=system,
                    user_prompt=prompt,
                    temperature=0.15,
                    max_tokens=max_tokens,
                )
                for prompt in prompts
            ]
        )

    async def _merge_drafts(
        self,
        question: str,
        route: RouteDecision,
        language: OutputLanguage,
        drafts: list[str],
        evidence_summary: str,
        *,
        history_context: str,
        mode: str,
        legal_instruction: str,
    ) -> str:
        if len(drafts) == 1:
            return drafts[0].strip()
        merge_prompt = (
            f"Question: {question}\nIntent: {route.intent}\n"
            f"Mode: {mode}\n"
            f"History:\n{history_context or 'No history.'}\n"
            f"Legal handling:\n{legal_instruction}\n"
            "Combine the following specialist outputs into one coherent answer:\n"
            + "\n\n".join(f"- Draft {idx + 1}: {text}" for idx, text in enumerate(drafts))
            + f"\nEvidence summary:\n{evidence_summary}\n"
        )
        return (
            await self.llm.generate(
                system_prompt=f"You are a merge agent. {language_instruction(language)}",
                user_prompt=merge_prompt,
                temperature=0.05,
                max_tokens=900,
            )
        ).strip()

    async def _repair_answer(
        self,
        *,
        answer: str,
        issues,
        language: OutputLanguage,
        evidence_summary: str,
        history_context: str,
        legal_instruction: str,
    ) -> str:
        issue_lines = "\n".join(f"- {issue.type}: {issue.details}" for issue in issues)
        prompt = (
            "Rewrite the answer and fix all issues.\n"
            f"Issues:\n{issue_lines}\n"
            f"Current draft:\n{answer}\n"
            f"History context:\n{history_context or 'No history.'}\n"
            f"Evidence summary:\n{evidence_summary}\n"
            f"Legal handling:\n{legal_instruction}\n"
        )
        return await self.llm.generate(
            system_prompt=f"You are a strict repair assistant. {language_instruction(language)}",
            user_prompt=prompt,
            temperature=0.0,
            max_tokens=900,
        )

    def _refusal_response(
        self,
        *,
        request_id: str,
        language: OutputLanguage,
        trace: list[DecisionTraceStep],
        reason: str,
    ) -> QueryResponse:
        message = (
            "لا أستطيع المساعدة في هذا الطلب لأنه يتضمن محتوى غير مسموح."
            if language == "ar"
            else "I cannot help with this request because it contains disallowed content."
        )
        return QueryResponse(
            request_id=request_id,
            answer=message,
            status="blocked",
            language=language,
            citations=[],
            confidence=None,
            validation=None,
            validation_issues=[],
            decision_trace=trace,
            trace=trace,
            escalation=Escalation(triggered=False, reason=reason),
        )

    def _local_guardrail_violation(self, question: str) -> str | None:
        lowered = question.lower()
        for category, terms in PROHIBITED_KEYWORDS.items():
            if any(term in lowered for term in terms):
                return category
        return None

    def _summarize_evidence(self, chunks: list[KnowledgeChunk]) -> str:
        if not chunks:
            return ""
        lines = []
        for chunk in chunks[:8]:
            snippet = " ".join(chunk.text.split())[:260]
            lines.append(f"[{chunk.source_id}/{chunk.chunk_id}] {snippet}")
        return "\n".join(lines)

    def _build_citations(self, chunks: list[KnowledgeChunk]) -> list[Citation]:
        citations: list[Citation] = []
        for chunk in chunks:
            citations.append(
                Citation(
                    source_id=chunk.source_id,
                    chunk_id=chunk.chunk_id,
                    relevance_score=chunk.relevance_score,
                    text=chunk.text[:240],
                    metadata=chunk.metadata,
                )
            )
        return citations

    async def _augment_article_evidence(
        self,
        *,
        question: str,
        article_number: int,
        evidence: list[KnowledgeChunk],
        top_k: int,
    ) -> tuple[list[KnowledgeChunk], bool]:
        if any(self._chunk_mentions_article(chunk, article_number) for chunk in evidence):
            return evidence, False

        targeted_query = f"{question} المادة {article_number} النص الكامل"
        retrieval = await self.integrations.retrieve(targeted_query, top_k=max(10, top_k))
        extra = retrieval.data.chunks
        if not extra:
            return evidence, False

        merged: list[KnowledgeChunk] = []
        seen: set[str] = set()
        for chunk in [*evidence, *extra]:
            key = f"{chunk.source_id}|{chunk.chunk_id}"
            if key in seen:
                continue
            seen.add(key)
            merged.append(chunk)
        return merged[: max(top_k, len(evidence))], True

    @staticmethod
    def _extract_requested_article(question: str) -> int | None:
        normalized = OrchestrationService._normalize_digits((question or "").lower())
        patterns = (
            r"(?:المادة|الماده|مادة|ماده|article)\s*(?:رقم|number|no\.?)?\s*([0-9]{1,3})",
            r"رقم\s*(?:المادة|الماده|مادة|ماده)\s*([0-9]{1,3})",
        )
        for pattern in patterns:
            match = re.search(pattern, normalized, flags=re.IGNORECASE)
            if match:
                try:
                    return int(match.group(1))
                except ValueError:
                    return None
        return None

    @staticmethod
    def _normalize_digits(text: str) -> str:
        trans = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")
        return (text or "").translate(trans)

    def _direct_article_answer(
        self,
        *,
        article_number: int,
        evidence: list[KnowledgeChunk],
        language: OutputLanguage,
    ) -> str | None:
        matches = [chunk for chunk in evidence if self._chunk_mentions_article(chunk, article_number)]
        if not matches:
            return None

        best_doc_id = self._select_best_article_doc(matches)
        doc_matches = [chunk for chunk in matches if str(chunk.metadata.get("doc_id") or "") == best_doc_id]
        if not doc_matches:
            doc_matches = matches

        doc_matches.sort(key=lambda chunk: int(chunk.metadata.get("chunk_number") or 0))
        unique_parts: list[str] = []
        seen_parts: set[str] = set()
        for chunk in doc_matches:
            candidate_parts = [
                ("prev", str(chunk.metadata.get("context_prev") or "")),
                ("main", chunk.text or ""),
                ("next", str(chunk.metadata.get("context_next") or "")),
            ]
            for part_kind, part in candidate_parts:
                if part_kind != "main" and not self._context_belongs_to_article(part, article_number):
                    continue
                cleaned = " ".join(part.split()).strip()
                if len(cleaned) < 25:
                    continue
                key = cleaned[:220]
                if key in seen_parts:
                    continue
                seen_parts.add(key)
                unique_parts.append(cleaned)

        if not unique_parts:
            return None

        passage = "\n".join(unique_parts)
        passage = passage[:2200]
        if len(passage.split()) < 12:
            return None

        if language == "ar":
            return f"النص المتاح للمادة رقم ({article_number}) من المصدر المسترجع:\n{passage}"
        return f"Retrieved text for Article ({article_number}) from evidence:\n{passage}"

    @staticmethod
    def _select_best_article_doc(chunks: list[KnowledgeChunk]) -> str:
        by_doc: dict[str, float] = {}
        for chunk in chunks:
            doc_id = str(chunk.metadata.get("doc_id") or chunk.source_id)
            by_doc[doc_id] = by_doc.get(doc_id, 0.0) + float(chunk.relevance_score)
        if not by_doc:
            return ""
        return max(by_doc.items(), key=lambda item: item[1])[0]

    def _chunk_mentions_article(self, chunk: KnowledgeChunk, article_number: int) -> bool:
        n = str(article_number)
        heading = " ".join(chunk.metadata.get("heading_breadcrumb") or [])
        section = str(chunk.metadata.get("section_label") or "")
        haystack = self._normalize_digits(
            f"{heading} {section} {chunk.text} {chunk.metadata.get('document_title') or ''}"
        ).lower()
        collapsed = re.sub(r"\s+", "", haystack)
        return (
            f"الماده{n}" in collapsed
            or f"المادة{n}" in collapsed
            or f"article{n}" in collapsed
            or re.search(rf"\b{n}\b", section) is not None
        )

    def _context_belongs_to_article(self, text: str, article_number: int) -> bool:
        normalized = self._normalize_digits((text or "").lower())
        collapsed = re.sub(r"\s+", "", normalized)
        has_article_marker = any(marker in collapsed for marker in ("الماده", "المادة", "article"))
        if not has_article_marker:
            return True
        n = str(article_number)
        return f"الماده{n}" in collapsed or f"المادة{n}" in collapsed or f"article{n}" in collapsed

    def _answer_mentions_article(self, answer: str, article_number: int) -> bool:
        normalized = self._normalize_digits((answer or "").lower())
        collapsed = re.sub(r"\s+", "", normalized)
        n = str(article_number)
        return (
            f"الماده{n}" in collapsed
            or f"المادة{n}" in collapsed
            or f"article{n}" in collapsed
            or re.search(rf"\b{n}\b", normalized) is not None
        )

    def _rank_and_filter_evidence(
        self,
        *,
        question: str,
        chunks: list[KnowledgeChunk],
        language: OutputLanguage,
        max_chunks: int,
    ) -> tuple[list[KnowledgeChunk], dict[str, float | int | str]]:
        if not chunks:
            return [], {
                "quality": "poor",
                "query_term_coverage": 0.0,
                "avg_relevance": 0.0,
                "dropped_chunks": 0,
                "noisy_kept_chunks": 0,
            }

        query_terms = self._extract_query_terms(question)
        scored: list[tuple[float, int, bool, KnowledgeChunk]] = []
        for chunk in chunks:
            overlap = self._term_overlap_count(chunk.text, query_terms)
            noisy = self._text_is_noisy(chunk.text, language)
            adjusted_score = float(chunk.relevance_score) + min(0.18, overlap * 0.06) - (0.20 if noisy else 0.0)
            scored.append((adjusted_score, overlap, noisy, chunk))
        scored.sort(key=lambda item: item[0], reverse=True)

        filtered: list[KnowledgeChunk] = []
        matched_terms: set[str] = set()
        for _, overlap, noisy, chunk in scored:
            strong_relevance = float(chunk.relevance_score) >= 0.63
            keep = (not noisy) and (overlap > 0 or strong_relevance)
            if not keep:
                continue
            filtered.append(chunk)
            text_lower = (chunk.text or "").lower()
            for term in query_terms:
                if term in text_lower:
                    matched_terms.add(term)

        if not filtered:
            fallback_clean = [chunk for _, _, noisy, chunk in scored if not noisy]
            if fallback_clean:
                filtered = fallback_clean[: max(1, min(max_chunks, 2))]
            else:
                filtered = [scored[0][3]]
            for chunk in filtered:
                text_lower = (chunk.text or "").lower()
                for term in query_terms:
                    if term in text_lower:
                        matched_terms.add(term)

        filtered = filtered[:max(1, max_chunks)]
        dropped_chunks = max(0, len(chunks) - len(filtered))
        avg_relevance = (
            sum(float(chunk.relevance_score) for chunk in filtered) / len(filtered) if filtered else 0.0
        )
        coverage = len(matched_terms) / max(1, len(query_terms))
        noisy_kept = sum(1 for chunk in filtered if self._text_is_noisy(chunk.text, language))

        if not filtered or coverage < 0.20 or avg_relevance < 0.58 or noisy_kept > 0:
            quality = "poor"
        elif coverage < 0.45 or avg_relevance < 0.65:
            quality = "fair"
        else:
            quality = "good"

        metrics: dict[str, float | int | str] = {
            "quality": quality,
            "query_term_coverage": round(coverage, 4),
            "avg_relevance": round(avg_relevance, 4),
            "dropped_chunks": dropped_chunks,
            "noisy_kept_chunks": noisy_kept,
        }
        return filtered, metrics

    @staticmethod
    def _extract_query_terms(question: str) -> list[str]:
        normalized_question = OrchestrationService._normalize_digits((question or "").lower())
        tokens = re.findall(r"[A-Za-z\u0600-\u06FF]{3,}", normalized_question)
        number_tokens = re.findall(r"\b[0-9]{1,3}\b", normalized_question)
        stopwords = {
            "what",
            "latest",
            "about",
            "with",
            "from",
            "that",
            "this",
            "have",
            "your",
            "policy",
            "are",
            "the",
            "في",
            "من",
            "على",
            "الى",
            "إلى",
            "عن",
            "ما",
            "هي",
            "هل",
            "هذا",
            "هذه",
            "ذلك",
            "التي",
            "الذي",
        }
        terms = [token for token in tokens if token not in stopwords]
        unique_terms: list[str] = []
        for term in terms:
            if term not in unique_terms:
                unique_terms.append(term)
        for token in number_tokens:
            if token not in unique_terms:
                unique_terms.append(token)
        if unique_terms:
            return unique_terms[:10]
        return (tokens + number_tokens)[:6]

    @staticmethod
    def _term_overlap_count(text: str, query_terms: list[str]) -> int:
        lowered = (text or "").lower()
        return sum(1 for term in query_terms if term in lowered)

    @staticmethod
    def _text_is_noisy(text: str, language: OutputLanguage) -> bool:
        cleaned = " ".join((text or "").split())
        if len(cleaned) < 40:
            return False

        tokens = re.findall(r"[A-Za-z\u0600-\u06FF0-9]+", cleaned)
        if len(tokens) < 4:
            return False

        digit_tokens = sum(1 for token in tokens if any(ch.isdigit() for ch in token))
        short_tokens = sum(1 for token in tokens if len(token) <= 2)
        punct_count = sum(1 for ch in cleaned if not ch.isalnum() and not ch.isspace())

        if (digit_tokens / len(tokens)) >= 0.30:
            return True
        if (short_tokens / len(tokens)) >= 0.45:
            return True
        if (punct_count / max(1, len(cleaned))) >= 0.20:
            return True

        letters = [char for char in cleaned if char.isalpha()]
        if not letters:
            return False
        arabic_letters = sum(1 for char in letters if "\u0600" <= char <= "\u06FF")
        latin_letters = sum(1 for char in letters if "a" <= char.lower() <= "z")
        if language == "ar":
            return (arabic_letters / len(letters)) < 0.55
        return (latin_letters / len(letters)) < 0.55

    @staticmethod
    def _evidence_quality_issue(
        *,
        require_evidence: bool,
        metrics: dict[str, float | int | str],
        citations: list[Citation],
    ) -> ValidationIssue | None:
        if not require_evidence:
            return None
        if not citations:
            return None

        quality = str(metrics.get("quality", "unknown")).lower()
        coverage = float(metrics.get("query_term_coverage", 1.0))
        avg_relevance = float(metrics.get("avg_relevance", 0.0))

        if quality == "poor":
            return ValidationIssue(
                type="weak_evidence_match",
                severity="high",
                details="Retrieved evidence quality is poor for the query (low coverage or noisy text).",
            )
        if quality == "fair" and (coverage < 0.35 or avg_relevance < 0.62):
            return ValidationIssue(
                type="weak_evidence_match",
                severity="medium",
                details="Retrieved evidence only partially matches the query terms.",
            )
        return None

    def _build_payload(
        self,
        *,
        req: QueryRequest,
        response: QueryResponse,
        trace: list[DecisionTraceStep],
        started: float,
        result: str,
        fallback_used: bool,
        policy_flags: dict,
        ticket_payload: dict | None = None,
        citations: list[dict] | None = None,
        evidence: list[dict] | None = None,
        confidence: dict | None = None,
        validation_issues: list[dict] | None = None,
    ) -> PersistencePayload:
        latency_ms = int((time.perf_counter() - started) * 1000)
        answer_text = response.answer if isinstance(response.answer, str) else response.answer.summary
        response_citations = response.citations or []
        resolved_language = response.language or (
            req.language if req.language in {"ar", "en"} else detect_language(answer_text)
        )
        return PersistencePayload(
            request_id=response.request_id,
            user_id=req.user_id or "anonymous",
            conversation_id=req.conversation_id or "default",
            route="/api/v1/query",
            latency_ms=latency_ms,
            result=result,
            policy_flags=policy_flags,
            question=req.question,
            answer=answer_text,
            language=resolved_language,
            decision_trace=[step.model_dump() for step in trace],
            confidence=confidence or (response.confidence.model_dump() if response.confidence else {}),
            citations=citations or [citation.model_dump() for citation in response_citations],
            evidence_refs=evidence or [],
            validation_issues=validation_issues or [],
            explanation={},
            ticket=ticket_payload,
            fallback_used=fallback_used,
            mode=req.mode,
            output_controls=req.output_controls.model_dump(),
        )

    def _build_legal_context(self, chunks: list[KnowledgeChunk], legal_query: bool) -> dict[str, object]:
        if not legal_query:
            return {"instruction": "Not a legal query.", "has_old_versions": False, "conflict_found": False}

        sorted_chunks = sorted(chunks, key=self._legal_sort_key, reverse=True)
        latest_chunk = sorted_chunks[0] if sorted_chunks else None
        old_versions = sorted_chunks[1:] if len(sorted_chunks) > 1 else []

        latest_hint = ""
        if latest_chunk is not None:
            latest_hint = f"Primary legal basis should come from source {latest_chunk.source_id}/{latest_chunk.chunk_id}."

        has_old_versions = bool(old_versions)
        conflict_found = self._detect_legal_conflict(chunks)
        instruction = (
            "Answer using the latest law or regulation as primary authority. "
            "Explicitly mention if older laws exist and offer to provide them when requested. "
            + latest_hint
        )
        return {
            "instruction": instruction.strip(),
            "has_old_versions": has_old_versions,
            "conflict_found": conflict_found,
        }

    def _legal_sort_key(self, chunk: KnowledgeChunk) -> tuple[int, str, float]:
        metadata = chunk.metadata or {}
        latest_flag = 1 if metadata.get("is_latest") else 0
        date_candidate = (
            str(
                metadata.get("effective_date")
                or metadata.get("published_at")
                or metadata.get("issued_at")
                or metadata.get("timestamp")
                or ""
            )
            .replace("Z", "")
            .strip()
        )
        parsed_date = ""
        if date_candidate:
            try:
                parsed_date = datetime.fromisoformat(date_candidate).strftime("%Y%m%d%H%M%S")
            except ValueError:
                parsed_date = date_candidate
        return latest_flag, parsed_date, float(chunk.relevance_score)

    def _detect_legal_conflict(self, chunks: list[KnowledgeChunk]) -> bool:
        if len(chunks) < 2:
            return False
        text = " ".join((chunk.text or "").lower() for chunk in chunks)
        has_allow = any(token in text for token in ("allow", "allowed", "permitted"))
        has_ban = any(token in text for token in ("ban", "forbid", "prohibit", "forbidden"))
        return has_allow and has_ban

    def _ensure_legal_disclosure(
        self,
        *,
        answer: str,
        language: OutputLanguage,
        legal_query: bool,
        has_old_versions: bool,
    ) -> str:
        if not legal_query:
            return answer
        lowered = answer.lower()
        if "older" in lowered or "previous version" in lowered or "النسخ" in answer or "القانون القديم" in answer:
            return answer
        suffix_en = (
            "\n\nNote: Older versions of this law may exist. If you want, I can summarize previous version(s) and key differences."
            if has_old_versions
            else "\n\nNote: If you want, I can also provide older versions of this law (if available) for comparison."
        )
        suffix_ar = (
            "\n\nملاحظة: قد توجد نسخ أقدم من هذا القانون. إذا رغبت، يمكنني تلخيص النسخ السابقة والفروقات الأساسية."
            if has_old_versions
            else "\n\nملاحظة: إذا رغبت، يمكنني أيضا تزويدك بالنسخ الأقدم من هذا القانون (إن توفرت) للمقارنة."
        )
        return answer.rstrip() + (suffix_ar if language == "ar" else suffix_en)

    def _format_history(self, history: list[dict]) -> str:
        if not history:
            return ""
        lines = []
        for item in history[-settings.HISTORY_LOOKBACK_MESSAGES :]:
            role = item.get("role", "user")
            content = " ".join(str(item.get("content") or "").split())[:320]
            lines.append(f"{role}: {content}")
        return "\n".join(lines)

    @staticmethod
    def _format_personalization(record) -> str:
        if record is None:
            return ""
        entries = []
        if getattr(record, "job", None):
            entries.append(f"Job: {record.job}")
        if getattr(record, "sector_type", None):
            entries.append(f"Sector type: {record.sector_type}")
        if getattr(record, "institution", None):
            entries.append(f"Institution: {record.institution}")
        if getattr(record, "language_pref", None):
            entries.append(f"Language preference: {record.language_pref}")
        if not entries:
            return ""
        entries.append("Tailor recommendations to the user profile.")
        return "\n".join(entries)

    @staticmethod
    def _format_memory(memory_profile: list[dict], memo: dict | None) -> str:
        lines: list[str] = []
        if memo and memo.get("summary_short"):
            lines.append(f"Latest memo: {memo['summary_short']}")
        for item in memory_profile[:8]:
            fact_type = item.get("fact_type")
            fact_value = item.get("fact_value")
            if fact_type and fact_value:
                lines.append(f"{fact_type}: {fact_value}")
        return "\n".join(lines)

    def _should_retrieve(self, req: QueryRequest, route: RouteDecision) -> bool:
        if req.mode == "fast":
            return route.legal_query or req.require_evidence or req.output_controls.include_evidence
        return route.retrieve_evidence

    def _cache_key(self, req: QueryRequest) -> str:
        normalized_question = " ".join(req.question.lower().split())
        return f"{req.user_id}|{req.conversation_id}|{req.mode}|{normalized_question}"

    def _is_cache_eligible(self, req: QueryRequest) -> bool:
        return (
            req.mode == "fast"
            and not req.require_evidence
            and not req.output_controls.include_evidence
            and not req.output_controls.include_validation_report
        )

    def _try_cache_hit(
        self,
        *,
        req: QueryRequest,
        request_id: str,
        language: OutputLanguage,
        trace: list[DecisionTraceStep],
    ) -> QueryResponse | None:
        if not self._is_cache_eligible(req):
            return None

        key = self._cache_key(req)
        cached = self._response_cache.get(key)
        if cached is None:
            return None
        if (time.time() - cached.created_at) > settings.RESPONSE_CACHE_TTL_S:
            self._response_cache.pop(key, None)
            return None

        trace.append(self._trace("cache_hit", "OrchestrationService", "Returned cached response for fast mode."))
        answer_only_mode = (
            "output_controls" not in req.model_fields_set
            and not req.output_controls.include_evidence
            and not req.output_controls.include_decision_trace
            and not req.output_controls.include_confidence
            and not req.output_controls.include_validation_report
        )
        if answer_only_mode:
            return QueryResponse(request_id=request_id, answer=cached.answer)

        return QueryResponse(
            request_id=request_id,
            answer=cached.answer,
            status="success",
            language=cached.language or language,
            citations=[],
            decision_trace=[],
            trace=[],
            confidence=None,
            validation=None,
            validation_issues=[],
            escalation=Escalation(triggered=False, reason="cache_hit"),
        )

    @staticmethod
    def _trace(step: str, component: str, reason: str, metadata: dict | None = None) -> DecisionTraceStep:
        return DecisionTraceStep(step=step, component=component, reason=reason, metadata=metadata or {})
