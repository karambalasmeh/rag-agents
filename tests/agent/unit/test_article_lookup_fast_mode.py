import pytest

from app.application.confidence import ConfidenceScorer
from app.application.escalation import EscalationEngine
from app.application.ministry_classifier import MinistryClassifier
from app.application.orchestration_service import OrchestrationService
from app.application.router import Router
from app.application.validation import ResponseValidator
from app.domain.contracts import GuardrailCheckResponse, KnowledgeChunk, RetrieveResponse, TicketCreateResponse
from app.domain.models import QueryRequest
from app.infrastructure.clients import IntegrationResult
from app.infrastructure.llm import MockLLMProvider


class _ArticleIntegrations:
    async def guardrail_check(self, request):
        return IntegrationResult(data=GuardrailCheckResponse(allowed=True, blocked=False, violations=[], risk_score=0.0))

    async def retrieve(self, query: str, top_k: int):
        chunk = KnowledgeChunk(
            source_id="foreign affairs ministry/law.pdf",
            chunk_id="law_c0026",
            text=(
                "الماده18 ا- يلتحق الملحق عند تعيينه، وعلى اساس التفرغ الكامل، بدوره تاهيليه "
                "لمده سته اشهر في المعهد."
            ),
            relevance_score=0.91,
            metadata={
                "doc_id": "law_doc_1",
                "chunk_number": 26,
                "heading_breadcrumb": ["الماده18"],
                "section_label": "18.1",
                "context_prev": "الماده17 نص سابق.",
                "context_next": "ب- وتحدد متطلبات التقييم الخاصه بالدوره بنجاح.",
            },
        )
        return IntegrationResult(data=RetrieveResponse(chunks=[chunk], metadata={"total_found": 1}))

    async def create_ticket(self, request):
        return IntegrationResult(data=TicketCreateResponse(ticket_id="T-1", status="open"))

    async def send_audit(self, request):
        return IntegrationResult(data={"success": True})


class _Repo:
    def __init__(self) -> None:
        self.count = 0

    def increment_violation(self, user_id: str, reason: str, request_id: str | None = None, blocked: bool = False) -> int:
        self.count += 1
        return self.count

    def get_violation_count(self, user_id: str) -> int:
        return self.count

    def persist_query(self, payload):
        return None


@pytest.mark.asyncio
async def test_fast_mode_article_lookup_returns_direct_article_text() -> None:
    service = OrchestrationService(
        llm=MockLLMProvider(),
        integrations=_ArticleIntegrations(),
        repository=_Repo(),
        router=Router(),
        validator=ResponseValidator(),
        confidence_scorer=ConfidenceScorer(),
        escalation_engine=EscalationEngine(),
        ministry_classifier=MinistryClassifier(llm_provider=MockLLMProvider()),
    )

    request = QueryRequest(
        user_id="u_article",
        conversation_id="c_article",
        question="اعطيني المادة رقم 18 من نظام السلك الدبلوماسي الاردني",
        mode="fast",
        require_evidence=True,
        output_controls={
            "include_evidence": True,
            "include_decision_trace": True,
            "include_confidence": True,
            "include_validation_report": True,
        },
    )

    execution = await service.execute_query(request)
    answer_text = str(execution.response.answer)

    assert "(18)" in answer_text
    assert "يلتحق الملحق" in answer_text
    assert execution.response.citations is not None
    assert len(execution.response.citations) >= 1


def test_extract_requested_article_supports_arabic_digits() -> None:
    value = OrchestrationService._extract_requested_article("اعطيني المادة رقم ١٨ من النظام")
    assert value == 18
