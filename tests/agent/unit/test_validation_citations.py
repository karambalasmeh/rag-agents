from app.application.validation import ResponseValidator
from app.domain.contracts import KnowledgeChunk
from app.domain.models import Citation


def test_validator_requires_citations_when_evidence_requested() -> None:
    validator = ResponseValidator()
    issues = validator.validate(
        answer="This policy increases growth by 10%.",
        expected_language="en",
        citations=[],
        include_evidence=True,
        evidence_chunks=[],
    )
    assert any(issue.type == "missing_citations" for issue in issues)


def test_validator_detects_language_mismatch() -> None:
    validator = ResponseValidator()
    issues = validator.validate(
        answer="This answer is in English.",
        expected_language="ar",
        citations=[],
        include_evidence=False,
        evidence_chunks=[],
    )
    assert any(issue.type == "language_mismatch" for issue in issues)


def test_validator_detects_answer_evidence_conflict() -> None:
    validator = ResponseValidator()
    citations = [Citation(source_id="s1", chunk_id="c1", relevance_score=0.9)]
    evidence = [
        KnowledgeChunk(
            source_id="s1",
            chunk_id="c1",
            text="The policy is forbidden under current regulation.",
            relevance_score=0.9,
        )
    ]
    issues = validator.validate(
        answer="The policy is fully allowed and encouraged.",
        expected_language="en",
        citations=citations,
        include_evidence=True,
        evidence_chunks=evidence,
    )
    assert any(issue.type == "answer_evidence_conflict" for issue in issues)


def test_validator_flags_brief_answer_when_evidence_requested() -> None:
    validator = ResponseValidator()
    citations = [Citation(source_id="s1", chunk_id="c1", relevance_score=0.9, text="Policy evidence text.")]
    issues = validator.validate(
        answer="Brief answer only.",
        expected_language="en",
        citations=citations,
        include_evidence=True,
        evidence_chunks=[],
    )
    assert any(issue.type == "answer_too_brief" for issue in issues)


def test_validator_flags_noisy_citations() -> None:
    validator = ResponseValidator()
    citations = [
        Citation(
            source_id="s1",
            chunk_id="c1",
            relevance_score=0.4,
            text="1x 2y z3 4w 5q : : : ??? 0a 1b 2c 3d noisy noisy noisy",
        ),
        Citation(
            source_id="s2",
            chunk_id="c2",
            relevance_score=0.42,
            text="abc1 def2 ghi3 jkl4 mno5 pqr6 stu7 vwx8 yza9 !!! ???",
        ),
    ]
    issues = validator.validate(
        answer="This is a short evidence-backed answer that should trigger checks.",
        expected_language="en",
        citations=citations,
        include_evidence=True,
        evidence_chunks=[],
    )
    assert any(issue.type == "weak_citation_relevance" for issue in issues)
    assert any(issue.type == "noisy_citation_text" for issue in issues)
