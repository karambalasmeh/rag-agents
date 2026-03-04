from __future__ import annotations

from dataclasses import dataclass, field

from app.domain.models import QueryRequest


@dataclass(frozen=True)
class RouteDecision:
    intent: str
    topic: str
    complexity: str
    specialists: list[str] = field(default_factory=list)
    retrieve_evidence: bool = True
    legal_query: bool = False


class Router:
    TOPIC_KEYWORDS = {
        "economy": (
            "economy",
            "economic",
            "inflation",
            "gdp",
            "investment",
            "trade",
            "اقتصاد",
            "استثمار",
            "تضخم",
            "تجارة",
        ),
        "health": (
            "health",
            "hospital",
            "medical",
            "public health",
            "clinic",
            "صحة",
            "مستشفى",
            "طبي",
            "نفايات طبية",
        ),
        "education": (
            "education",
            "school",
            "university",
            "curriculum",
            "تعليم",
            "مدرسة",
            "جامعة",
            "منهاج",
        ),
        "energy": (
            "energy",
            "electricity",
            "power",
            "renewable",
            "oil",
            "gas",
            "طاقة",
            "كهرباء",
            "نفط",
            "غاز",
            "متجددة",
        ),
        "water": (
            "water",
            "irrigation",
            "groundwater",
            "water supply",
            "مياه",
            "ري",
            "مياه جوفية",
        ),
        "transport": (
            "transport",
            "traffic",
            "road",
            "aviation",
            "maritime",
            "نقل",
            "مواصلات",
            "مرور",
            "طرق",
            "سيارة",
            "مركبة",
            "ترخيص مركبة",
        ),
        "labour": (
            "labor",
            "labour",
            "employment",
            "worker",
            "employee",
            "عمل",
            "عمال",
            "توظيف",
            "موظف",
        ),
        "justice": (
            "justice",
            "court",
            "legal",
            "judicial",
            "prosecution",
            "عدالة",
            "قضاء",
            "محكمة",
            "نيابة",
            "قانون",
        ),
    }

    LEGAL_KEYWORDS = (
        "law",
        "regulation",
        "bylaw",
        "decree",
        "legislation",
        "legal",
        "statute",
        "employee law",
        "labor law",
        "employment law",
        "قانون",
        "نظام",
        "تشريع",
        "تعليمات",
        "مادة",
        "ترخيص",
        "رخصة",
    )

    def route(self, req: QueryRequest) -> RouteDecision:
        question = req.question.lower()
        intent = self._intent(question, req.tasking.response_type)
        topic = self._topic(question)
        complexity = self._complexity(question, intent)
        legal_query = self._is_legal(question)
        specialists = self._specialists(intent, complexity, legal_query)
        retrieve = (
            legal_query
            or req.require_evidence
            or intent in {"compare", "analysis", "policy"}
            or complexity == "high"
        )
        return RouteDecision(
            intent=intent,
            topic=topic,
            complexity=complexity,
            specialists=specialists,
            retrieve_evidence=retrieve,
            legal_query=legal_query,
        )

    def _intent(self, question: str, response_type: str) -> str:
        if response_type == "comparison" or "compare" in question:
            return "compare"
        if "risk" in question or "impact" in question:
            return "analysis"
        if self._is_legal(question):
            return "legal"
        return "policy"

    def _topic(self, question: str) -> str:
        if self._is_legal(question):
            return "law"
        for topic, keywords in self.TOPIC_KEYWORDS.items():
            if any(keyword in question for keyword in keywords):
                return topic
        return "general"

    def _complexity(self, question: str, intent: str) -> str:
        long_query = len(question.split()) > 22
        multi_domain = sum(1 for keys in self.TOPIC_KEYWORDS.values() if any(k in question for k in keys)) > 1
        if intent == "compare" or long_query or multi_domain:
            return "high"
        if len(question.split()) > 10 or intent == "legal":
            return "medium"
        return "low"

    def _specialists(self, intent: str, complexity: str, legal_query: bool) -> list[str]:
        if legal_query:
            return ["legal_specialist", "policy_specialist"]
        if intent == "compare":
            return ["compare_specialist", "policy_specialist"]
        if complexity == "high":
            return ["policy_specialist", "risk_specialist", "fact_specialist"]
        return ["policy_specialist"]

    def _is_legal(self, question: str) -> bool:
        return any(keyword in question for keyword in self.LEGAL_KEYWORDS)
