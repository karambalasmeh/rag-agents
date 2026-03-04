from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Sequence

from app.application.language import detect_language
from app.domain.contracts import KnowledgeChunk
from app.domain.models import Citation, OutputLanguage, ValidationIssue


@dataclass(frozen=True)
class ValidationConfig:
    require_source_fields: bool = True
    min_words_with_evidence: int = 18
    weak_relevance_threshold: float = 0.58
    noisy_token_ratio_threshold: float = 0.30
    contradiction_terms: tuple[tuple[str, str], ...] = (
        ("allow", "forbid"),
        ("increase", "decrease"),
        ("safe", "dangerous"),
        ("\u0645\u0633\u0645\u0648\u062d", "\u0645\u0645\u0646\u0648\u0639"),
        ("\u0632\u064a\u0627\u062f\u0629", "\u0627\u0646\u062e\u0641\u0627\u0636"),
    )


class ResponseValidator:
    def __init__(self, config: ValidationConfig | None = None) -> None:
        self.config = config or ValidationConfig()

    def validate(
        self,
        answer: str,
        expected_language: OutputLanguage,
        citations: Sequence[Citation],
        include_evidence: bool,
        evidence_chunks: Sequence[KnowledgeChunk],
    ) -> list[ValidationIssue]:
        issues: list[ValidationIssue] = []
        normalized = (answer or "").strip()

        if not normalized:
            issues.append(self._issue("empty_answer", "high", "Answer draft is empty."))
            return issues

        if detect_language(normalized) != expected_language:
            issues.append(
                self._issue(
                    "language_mismatch",
                    "high",
                    f"Answer language does not match expected `{expected_language}`.",
                )
            )

        if include_evidence:
            if not citations:
                issues.append(self._issue("missing_citations", "high", "Evidence output requested but citations are empty."))
            for citation in citations:
                if self.config.require_source_fields and (not citation.source_id or not citation.chunk_id):
                    issues.append(self._issue("invalid_citation", "high", "Citation requires source_id and chunk_id."))
            if self._is_too_brief_for_evidence(normalized):
                issues.append(
                    self._issue(
                        "answer_too_brief",
                        "medium",
                        "Answer is too brief for an evidence-backed response.",
                    )
                )
            if self._has_weak_citation_relevance(citations):
                issues.append(
                    self._issue(
                        "weak_citation_relevance",
                        "medium",
                        "Most citations have weak relevance scores for this answer.",
                    )
                )
            if self._has_noisy_citation_text(citations):
                issues.append(
                    self._issue(
                        "noisy_citation_text",
                        "medium",
                        "Evidence text appears noisy or OCR-corrupted in most citations.",
                    )
                )

        if self._has_term_conflict(normalized):
            issues.append(self._issue("conflicting_evidence", "medium", "Answer contains contradictory claims."))

        if self._evidence_contradicts_answer(normalized, evidence_chunks):
            issues.append(
                self._issue(
                    "answer_evidence_conflict",
                    "medium",
                    "Answer appears to contradict retrieved evidence.",
                )
            )

        return self._dedupe(issues)

    def recommend_actions(self, issues: Sequence[ValidationIssue]) -> list[str]:
        mapping = {
            "empty_answer": "Regenerate a complete answer.",
            "language_mismatch": "Rewrite answer in detected user language only.",
            "missing_citations": "Attach at least one valid citation.",
            "invalid_citation": "Provide citations with source_id and chunk_id.",
            "answer_too_brief": "Expand the answer with concrete, cited policy details.",
            "weak_citation_relevance": "Retrieve stronger evidence and replace weak citations.",
            "noisy_citation_text": "Exclude corrupted chunks and use cleaner source passages.",
            "weak_evidence_match": "Use evidence that explicitly matches the key query terms.",
            "conflicting_evidence": "Resolve contradictory statements before response.",
            "answer_evidence_conflict": "Align claims with retrieved evidence.",
        }
        recommended: list[str] = []
        for issue in issues:
            action = mapping.get(issue.type)
            if action and action not in recommended:
                recommended.append(action)
        return recommended

    def _has_term_conflict(self, answer: str) -> bool:
        lowered = answer.lower()
        for positive, negative in self.config.contradiction_terms:
            if positive in lowered and negative in lowered:
                return True
        return False

    def _evidence_contradicts_answer(self, answer: str, evidence_chunks: Sequence[KnowledgeChunk]) -> bool:
        lowered_answer = answer.lower()
        allow_markers = ("allow", "allowed", "permitted", "\u0645\u0633\u0645\u0648\u062d")
        deny_markers = ("forbid", "forbidden", "ban", "\u0645\u0645\u0646\u0648\u0639")
        evidence_text = " ".join(chunk.text.lower() for chunk in evidence_chunks)
        answer_allows = any(token in lowered_answer for token in allow_markers)
        answer_denies = any(token in lowered_answer for token in deny_markers)
        evidence_allows = any(token in evidence_text for token in allow_markers)
        evidence_denies = any(token in evidence_text for token in deny_markers)
        return (answer_allows and evidence_denies) or (answer_denies and evidence_allows)

    def _is_too_brief_for_evidence(self, answer: str) -> bool:
        return len(answer.split()) < self.config.min_words_with_evidence

    def _has_weak_citation_relevance(self, citations: Sequence[Citation]) -> bool:
        citation_list = list(citations)
        if len(citation_list) < 2:
            return False
        weak = [cite for cite in citation_list if float(cite.relevance_score) < self.config.weak_relevance_threshold]
        return len(weak) >= max(2, len(citation_list) // 2)

    def _has_noisy_citation_text(self, citations: Sequence[Citation]) -> bool:
        citation_list = [cite for cite in citations if cite.text]
        if len(citation_list) < 2:
            return False
        noisy = [cite for cite in citation_list if self._looks_noisy_text(cite.text or "")]
        return len(noisy) >= max(2, len(citation_list) // 2)

    def _looks_noisy_text(self, text: str) -> bool:
        cleaned = " ".join((text or "").split())
        if len(cleaned) < 40:
            return False

        tokens = re.findall(r"[A-Za-z\u0600-\u06FF0-9]+", cleaned)
        if len(tokens) < 4:
            return False

        digit_tokens = sum(1 for token in tokens if any(ch.isdigit() for ch in token))
        short_tokens = sum(1 for token in tokens if len(token) <= 2)
        punct_count = sum(1 for ch in cleaned if not ch.isalnum() and not ch.isspace())
        punct_ratio = punct_count / max(1, len(cleaned))

        return (
            (digit_tokens / len(tokens)) >= self.config.noisy_token_ratio_threshold
            or (short_tokens / len(tokens)) >= 0.45
            or punct_ratio >= 0.20
        )

    @staticmethod
    def _issue(issue_type: str, severity: str, details: str) -> ValidationIssue:
        return ValidationIssue(type=issue_type, severity=severity, details=details)

    @staticmethod
    def _dedupe(issues: Sequence[ValidationIssue]) -> list[ValidationIssue]:
        seen: set[tuple[str, str]] = set()
        unique: list[ValidationIssue] = []
        for issue in issues:
            key = (issue.type, issue.details)
            if key in seen:
                continue
            seen.add(key)
            unique.append(issue)
        return unique
