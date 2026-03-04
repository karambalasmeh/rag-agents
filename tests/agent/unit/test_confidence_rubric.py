from app.application.confidence import ConfidenceScorer
from app.domain.models import Citation, ValidationIssue


def test_confidence_low_with_high_severity_issues() -> None:
    scorer = ConfidenceScorer()
    issues = [
        ValidationIssue(type="missing_citations", severity="high", details="missing"),
        ValidationIssue(type="language_mismatch", severity="high", details="language mismatch"),
    ]
    score = scorer.score(
        answer="A policy answer without evidence",
        citations=[],
        validation_issues=issues,
        signals={"repair_attempts": 2},
    )

    assert score.level == "low"
    assert score.score <= 0.45
    assert score.signals["high_issues"] == 2


def test_confidence_high_when_clean_and_cited() -> None:
    scorer = ConfidenceScorer()
    citations = [
        Citation(source_id="s1", chunk_id="c1", relevance_score=0.9),
        Citation(source_id="s2", chunk_id="c2", relevance_score=0.88),
    ]
    score = scorer.score(
        answer="Policy reform improved service quality and reduced waiting times significantly.",
        citations=citations,
        validation_issues=[],
        signals={},
    )

    assert score.level == "high"
    assert score.score >= 0.75


def test_confidence_drops_with_noisy_low_relevance_citations() -> None:
    scorer = ConfidenceScorer()
    citations = [
        Citation(
            source_id="s1",
            chunk_id="c1",
            relevance_score=0.45,
            text="a1 b2 c3 d4 e5 f6 g7 h8 i9 ??? ::: noisy text 000",
        ),
        Citation(
            source_id="s1",
            chunk_id="c2",
            relevance_score=0.48,
            text="x1 y2 z3 q4 w5 e6 r7 t8 y9 !!! ### 123 456",
        ),
        Citation(
            source_id="s1",
            chunk_id="c3",
            relevance_score=0.50,
            text="n1 m2 k3 j4 h5 g6 f7 d8 s9 ... ??? !!!",
        ),
    ]
    score = scorer.score(
        answer="A short answer.",
        citations=citations,
        validation_issues=[],
        signals={"evidence_quality": "poor", "query_term_coverage": 0.1},
    )

    assert score.level in {"low", "medium"}
    assert score.score < 0.75
    assert score.signals["low_relevance_citations"] >= 2
