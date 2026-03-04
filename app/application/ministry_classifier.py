from __future__ import annotations

from dataclasses import dataclass

from app.application.language import language_instruction
from app.domain.models import MinistryClassification, OutputLanguage


@dataclass(frozen=True)
class _Rule:
    ministry_id: str
    ministry_name: str
    keywords: tuple[str, ...]


RULES = (
    _Rule("moi", "Ministry of Interior", ("interior", "internal security", "police", "civil status", "governorate", "المتصرف", "الداخلية", "الامن العام", "الأمن العام")),
    _Rule("mofae", "Ministry of Foreign Affairs and Expatriates", ("foreign affairs", "diplomacy", "international relations", "consular", "expatriate", "embassy", "الخارجية", "الدبلوماسية")),
    _Rule("mof", "Ministry of Finance", ("finance", "budget", "tax", "taxation", "public debt", "fiscal", "الموازنة", "الضرائب", "المالية")),
    _Rule("moj", "Ministry of Justice", ("justice", "court", "judicial", "prosecution", "litigation", "العدل", "المحاكم", "القضاء")),
    _Rule("moawqaf", "Ministry of Awqaf, Islamic Affairs and Holy Places", ("awqaf", "islamic affairs", "holy places", "mosque", "fatwa", "الأوقاف", "الشؤون الإسلامية")),
    _Rule("moe", "Ministry of Education", ("education", "school", "curriculum", "teacher", "k-12", "التعليم", "المدارس", "المناهج")),
    _Rule("mohesr", "Ministry of Higher Education and Scientific Research", ("higher education", "university", "scientific research", "scholarship", "accreditation", "التعليم العالي", "البحث العلمي", "الجامعات")),
    _Rule("moh", "Ministry of Health", ("health", "hospital", "medical", "public health", "vaccination", "الصحة", "المستشفى", "المستشفيات")),
    _Rule("moa", "Ministry of Agriculture", ("agriculture", "farming", "livestock", "crop", "food production", "الزراعة", "الثروة الحيوانية")),
    _Rule("moits", "Ministry of Industry, Trade and Supply", ("industry", "trade", "supply", "consumer protection", "market regulation", "الصناعة", "التجارة", "التموين")),
    _Rule("memr", "Ministry of Energy and Mineral Resources", ("energy", "electricity", "oil", "gas", "mining", "minerals", "الطاقة", "الموارد المعدنية", "الكهرباء")),
    _Rule("mowi", "Ministry of Water and Irrigation", ("water", "irrigation", "groundwater", "water infrastructure", "hydrology", "المياه", "الري")),
    _Rule("mopwh", "Ministry of Public Works and Housing", ("public works", "housing", "infrastructure", "roads", "bridges", "government buildings", "الأشغال", "الإسكان")),
    _Rule("mot", "Ministry of Transport", ("transport", "transportation", "aviation", "maritime", "rail", "land transport", "النقل", "المرور")),
    _Rule("modee", "Ministry of Digital Economy and Entrepreneurship", ("digital economy", "ict", "startup", "entrepreneurship", "digital transformation", "cyber", "الاقتصاد الرقمي", "ريادة الأعمال")),
    _Rule("mopic", "Ministry of Planning and International Cooperation", ("planning", "development project", "international cooperation", "foreign aid", "donor", "التخطيط", "التعاون الدولي")),
    _Rule("moinv", "Ministry of Investment", ("investment", "investor", "investment opportunity", "investment law", "الاستثمار", "المستثمر")),
    _Rule("mota", "Ministry of Tourism and Antiquities", ("tourism", "tourist", "antiquities", "archaeology", "heritage site", "السياحة", "الآثار", "الاثار")),
    _Rule("moc", "Ministry of Culture", ("culture", "arts", "cultural policy", "heritage", "creative", "الثقافة", "الفنون")),
    _Rule("moy", "Ministry of Youth", ("youth", "sports initiative", "youth center", "volunteer", "الشباب", "رياضة")),
    _Rule("mosd", "Ministry of Social Development", ("social development", "social welfare", "vulnerable groups", "disability", "family support", "التنمية الاجتماعية", "الرعاية الاجتماعية")),
    _Rule("mopa", "Ministry of Political and Parliamentary Affairs", ("parliamentary", "parliament", "political development", "election policy", "الشؤون السياسية", "البرلمانية")),
    _Rule("moenv", "Ministry of Environment", ("environment", "sustainability", "pollution", "climate", "biodiversity", "البيئة", "الاستدامة")),
    _Rule("mol", "Ministry of Labour", ("labour", "labor", "employment", "work permit", "wage", "job market", "العمل", "سوق العمل")),
)


class MinistryClassifier:
    def __init__(self, llm_provider) -> None:
        self.llm = llm_provider

    async def classify(self, question: str, language: OutputLanguage) -> MinistryClassification:
        lowered = question.lower()
        scores: list[tuple[int, _Rule]] = []
        for rule in RULES:
            score = sum(1 for keyword in rule.keywords if keyword in lowered)
            if score:
                scores.append((score, rule))

        if scores:
            scores.sort(key=lambda pair: pair[0], reverse=True)
            top_score, top_rule = scores[0]
            confidence = min(0.97, 0.56 + (top_score * 0.1))
            return MinistryClassification(
                ministry_id=top_rule.ministry_id,
                ministry_name=top_rule.ministry_name,
                confidence=confidence,
                rationale="Deterministic keyword mapping over ministry taxonomy.",
            )

        prompt = (
            "Classify the user question into one Jordanian ministry from this fixed list only. "
            "Return one line as: ministry_id|ministry_name|confidence(0-1)|rationale.\n"
            "Allowed ids: moi,mofae,mof,moj,moawqaf,moe,mohesr,moh,moa,moits,memr,mowi,mopwh,mot,"
            "modee,mopic,moinv,mota,moc,moy,mosd,mopa,moenv,mol.\n"
            f"Question: {question}"
        )
        completion = await self.llm.generate(
            system_prompt=f"You are a strict classifier. {language_instruction(language)}",
            user_prompt=prompt,
            temperature=0.0,
            max_tokens=160,
        )
        parts = [part.strip() for part in completion.split("|")]
        if len(parts) >= 4:
            try:
                confidence = float(parts[2])
            except ValueError:
                confidence = 0.45
            return MinistryClassification(
                ministry_id=parts[0] or "unknown",
                ministry_name=parts[1] or "Unknown Ministry",
                confidence=max(0.0, min(1.0, confidence)),
                rationale=parts[3] or "LLM fallback classification.",
            )

        return MinistryClassification(
            ministry_id="unknown",
            ministry_name="Unknown Ministry",
            confidence=0.3,
            rationale="No deterministic match and fallback parse failed.",
        )
