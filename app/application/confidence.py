from __future__ import annotations

import re
from typing import Any, Sequence

from app.domain.models import Citation, Confidence, ValidationIssue


class ConfidenceScorer:
    def score(
        self,
        answer: str,
        citations: Sequence[Citation],
        validation_issues: Sequence[ValidationIssue],
        signals: dict[str, Any] | None = None,
    ) -> Confidence:
        signals = dict(signals or {})
        score = 0.85
        reasons: list[str] = []

        high_issues = [issue for issue in validation_issues if issue.severity == "high"]
        medium_issues = [issue for issue in validation_issues if issue.severity == "medium"]
        low_issues = [issue for issue in validation_issues if issue.severity == "low"]

        score -= 0.30 * len(high_issues)
        score -= 0.15 * len(medium_issues)
        score -= 0.05 * len(low_issues)
        if high_issues:
            reasons.append(f"{len(high_issues)} high-severity validation issue(s).")
        if medium_issues:
            reasons.append(f"{len(medium_issues)} medium-severity validation issue(s).")

        answer_len = len((answer or "").split())
        citation_list = list(citations)
        citation_count = len(citation_list)

        if answer_len > 80 and citation_count < 2:
            score -= 0.10
            reasons.append("Long answer with low evidence coverage.")
        elif answer_len > 40 and citation_count == 0:
            score -= 0.08
            reasons.append("No evidence attached for multi-sentence answer.")
        elif answer_len < 18 and citation_count > 0:
            score -= 0.08
            reasons.append("Answer appears incomplete for the attached evidence.")

        avg_relevance = 0.0
        low_relevance_count = 0
        noisy_citation_count = 0
        unique_sources = 0
        if citation_list:
            avg_relevance = sum(max(0.0, min(1.0, float(cite.relevance_score))) for cite in citation_list) / citation_count
            low_relevance_count = sum(1 for cite in citation_list if float(cite.relevance_score) < 0.58)
            noisy_citation_count = sum(1 for cite in citation_list if self._looks_noisy_text(cite.text or ""))
            unique_sources = len({(cite.source_id or "").lower() for cite in citation_list if cite.source_id})

            if avg_relevance < 0.62:
                score -= 0.12
                reasons.append("Average citation relevance is weak.")
            elif avg_relevance < 0.68:
                score -= 0.06
                reasons.append("Average citation relevance is moderate.")

            if low_relevance_count >= max(2, citation_count // 2):
                score -= 0.08
                reasons.append("Most citations have low relevance scores.")

            if noisy_citation_count >= max(2, citation_count // 2):
                score -= 0.12
                reasons.append("Evidence text quality appears noisy/corrupted.")

            if unique_sources <= 1 and citation_count >= 3:
                score -= 0.07
                reasons.append("Evidence lacks source diversity.")

        evidence_quality = str(signals.get("evidence_quality", "")).lower()
        if evidence_quality == "poor":
            score -= 0.20
            reasons.append("Retrieved evidence quality is poor for this question.")
        elif evidence_quality == "fair":
            score -= 0.08
            reasons.append("Retrieved evidence quality is only fair.")

        query_term_coverage = self._to_float(signals.get("query_term_coverage"), default=1.0)
        if query_term_coverage < 0.25:
            score -= 0.10
            reasons.append("Evidence has low overlap with key query terms.")

        repair_attempts = int(signals.get("repair_attempts", 0))
        if repair_attempts:
            score -= min(0.15, 0.05 * repair_attempts)
            reasons.append(f"{repair_attempts} repair attempt(s) were required.")

        if signals.get("missing_evidence"):
            score -= 0.10
            reasons.append("Expected evidence could not be reliably retrieved.")

        score = max(0.0, min(1.0, score))
        if score >= 0.75:
            level = "high"
        elif score >= 0.45:
            level = "medium"
        else:
            level = "low"

        if not reasons:
            reasons.append("No major quality risks detected.")

        signals.update(
            {
                "answer_word_count": answer_len,
                "citation_count": citation_count,
                "avg_relevance": round(avg_relevance, 4),
                "low_relevance_citations": low_relevance_count,
                "noisy_citations": noisy_citation_count,
                "unique_sources": unique_sources,
                "high_issues": len(high_issues),
                "medium_issues": len(medium_issues),
                "low_issues": len(low_issues),
            }
        )
        return Confidence(score=score, level=level, rationale=reasons, reasons=reasons, signals=signals)

    @staticmethod
    def _to_float(value: Any, *, default: float) -> float:
        try:
            return float(value)
        except (TypeError, ValueError):
            return default

    @staticmethod
    def _looks_noisy_text(text: str) -> bool:
        cleaned = " ".join((text or "").split())
        if len(cleaned) < 40:
            return False

        tokens = re.findall(r"[A-Za-z\u0600-\u06FF0-9]+", cleaned)
        if len(tokens) < 4:
            return False

        digit_tokens = sum(1 for token in tokens if any(ch.isdigit() for ch in token))
        short_tokens = sum(1 for token in tokens if len(token) <= 2)
        punct_count = sum(1 for ch in cleaned if not ch.isalnum() and not ch.isspace())

        return (
            (digit_tokens / len(tokens)) >= 0.30
            or (short_tokens / len(tokens)) >= 0.45
            or (punct_count / max(1, len(cleaned))) >= 0.20
        )
