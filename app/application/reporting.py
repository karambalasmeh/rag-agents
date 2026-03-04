from __future__ import annotations

from dataclasses import dataclass
from io import BytesIO
import re
import zipfile
from xml.sax.saxutils import escape as xml_escape

from app.application.language import detect_language, language_instruction
from app.application.router import Router
from app.domain.models import QueryRequest, ReportRequest


@dataclass
class ReportArtifact:
    filename: str
    media_type: str
    content: bytes


class ReportService:
    def __init__(self, *, llm, integrations, repository, router: Router) -> None:
        self.llm = llm
        self.integrations = integrations
        self.repository = repository
        self.router = router

    async def generate(self, req: ReportRequest) -> ReportArtifact:
        language = detect_language(req.question)
        pseudo_query = QueryRequest(
            user_id=req.user_id,
            conversation_id=req.conversation_id,
            question=req.question,
            mode=req.mode,
            max_chunks=req.max_chunks,
        )
        route = self.router.route(pseudo_query)
        history = self.repository.get_recent_messages(req.conversation_id, limit=10)
        history_text = self._format_history(history)

        personalization_text = ""
        memory_text = ""
        if req.mode == "thinking":
            profile = self.repository.get_personalization(req.user_id)
            memory = self.repository.get_user_memory_profile(req.user_id, limit=12)
            memo = self.repository.get_latest_memo(req.conversation_id)
            personalization_text = self._format_personalization(profile)
            memory_text = self._format_memory(memory, memo)

        retrieval = await self.integrations.retrieve(req.question, req.max_chunks)
        chunks = retrieval.data.chunks
        evidence = self._format_evidence(chunks)

        prompt = (
            f"Question: {req.question}\n"
            f"Mode: {req.mode}\n"
            f"Topic: {route.topic}\n"
            f"History context:\n{history_text or 'No history'}\n"
            f"Personalization context:\n{personalization_text or 'No personalization profile'}\n"
            f"Memory context:\n{memory_text or 'No memory profile'}\n"
            f"Evidence:\n{evidence or 'No evidence'}\n"
            "Write a comprehensive government-policy report with these sections:\n"
            "1) Executive Summary\n"
            "2) Situation Analysis\n"
            "3) Legal/Regulatory Context\n"
            "4) Economic and Social Impact\n"
            "5) Risks and Mitigations\n"
            "6) Recommendations\n"
            "7) Suggested Next Actions\n"
            "For legal questions, prioritize the latest law and mention older versions can be provided on request.\n"
        )
        report_text = await self.llm.generate(
            system_prompt=(
                "You are a senior policy report writer. "
                f"{language_instruction(language)} "
                "Use clear headings and detailed but practical content."
            ),
            user_prompt=prompt,
            temperature=0.15,
            max_tokens=1600,
        )

        full_report = self._compose_report(req=req, report_text=report_text, evidence=evidence)
        if req.format == "docx":
            content = self._build_docx(full_report)
            return ReportArtifact(
                filename="policy_report.docx",
                media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                content=content,
            )

        content = self._build_pdf(full_report)
        return ReportArtifact(
            filename="policy_report.pdf",
            media_type="application/pdf",
            content=content,
        )

    @staticmethod
    def _compose_report(*, req: ReportRequest, report_text: str, evidence: str) -> str:
        header = (
            "Policy Intelligence Report\n"
            f"User ID: {req.user_id}\n"
            f"Conversation ID: {req.conversation_id}\n"
            f"Question: {req.question}\n"
            f"Mode: {req.mode}\n"
        )
        if req.include_evidence_table and evidence:
            return f"{header}\n{report_text}\n\nEvidence References:\n{evidence}"
        return f"{header}\n{report_text}"

    @staticmethod
    def _build_pdf(text: str) -> bytes:
        try:
            from reportlab.lib.pagesizes import A4
            from reportlab.lib.styles import getSampleStyleSheet
            from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer

            buffer = BytesIO()
            doc = SimpleDocTemplate(buffer, pagesize=A4)
            styles = getSampleStyleSheet()
            story = []
            for line in text.splitlines():
                if not line.strip():
                    story.append(Spacer(1, 8))
                    continue
                story.append(Paragraph(line.replace("&", "&amp;"), styles["BodyText"]))
                story.append(Spacer(1, 4))
            doc.build(story)
            return buffer.getvalue()
        except Exception:
            return ReportService._build_minimal_pdf(text)

    @staticmethod
    def _build_docx(text: str) -> bytes:
        try:
            from docx import Document

            document = Document()
            for line in text.splitlines():
                if not line.strip():
                    document.add_paragraph("")
                elif line.endswith(":") or (line and line == line.title() and len(line.split()) <= 6):
                    document.add_heading(line, level=2)
                else:
                    document.add_paragraph(line)
            output = BytesIO()
            document.save(output)
            return output.getvalue()
        except Exception:
            return ReportService._build_minimal_docx(text)

    @staticmethod
    def _build_minimal_pdf(text: str) -> bytes:
        lines = ReportService._normalize_lines(text, max_chars=95, max_lines=56)
        stream_lines = ["BT", "/F1 11 Tf", "50 780 Td", "14 TL"]
        for line in lines:
            safe = ReportService._pdf_escape(line)
            stream_lines.append(f"({safe}) Tj")
            stream_lines.append("T*")
        stream_lines.append("ET")
        stream = "\n".join(stream_lines).encode("latin-1", errors="replace")

        objects = [
            b"<< /Type /Catalog /Pages 2 0 R >>",
            b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
            b"<< /Length " + str(len(stream)).encode("ascii") + b" >>\nstream\n" + stream + b"\nendstream",
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        ]

        chunks = [b"%PDF-1.4\n"]
        xref_offsets = [0]
        for idx, obj in enumerate(objects, start=1):
            xref_offsets.append(sum(len(chunk) for chunk in chunks))
            chunks.append(f"{idx} 0 obj\n".encode("ascii"))
            chunks.append(obj + b"\n")
            chunks.append(b"endobj\n")
        xref_start = sum(len(chunk) for chunk in chunks)

        chunks.append(f"xref\n0 {len(objects) + 1}\n".encode("ascii"))
        chunks.append(b"0000000000 65535 f \n")
        for offset in xref_offsets[1:]:
            chunks.append(f"{offset:010d} 00000 n \n".encode("ascii"))
        chunks.append(
            (
                "trailer\n"
                f"<< /Size {len(objects) + 1} /Root 1 0 R >>\n"
                "startxref\n"
                f"{xref_start}\n"
                "%%EOF"
            ).encode("ascii")
        )
        return b"".join(chunks)

    @staticmethod
    def _build_minimal_docx(text: str) -> bytes:
        body_parts = []
        for line in ReportService._normalize_lines(text, max_chars=180, max_lines=450):
            escaped = xml_escape(line)
            body_parts.append(
                "<w:p><w:r><w:t xml:space=\"preserve\">"
                + escaped
                + "</w:t></w:r></w:p>"
            )
        if not body_parts:
            body_parts.append("<w:p><w:r><w:t>Empty report</w:t></w:r></w:p>")

        content_types_xml = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
  <Default Extension="xml" ContentType="application/xml"/>
  <Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
</Types>"""
        rels_xml = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>
</Relationships>"""
        document_xml = (
            "<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>"
            "<w:document xmlns:w=\"http://schemas.openxmlformats.org/wordprocessingml/2006/main\">"
            "<w:body>"
            + "".join(body_parts)
            + "<w:sectPr/></w:body></w:document>"
        )

        output = BytesIO()
        with zipfile.ZipFile(output, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("[Content_Types].xml", content_types_xml)
            zf.writestr("_rels/.rels", rels_xml)
            zf.writestr("word/document.xml", document_xml)
        return output.getvalue()

    @staticmethod
    def _pdf_escape(text: str) -> str:
        safe = text.encode("latin-1", errors="replace").decode("latin-1")
        safe = safe.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        return safe

    @staticmethod
    def _normalize_lines(text: str, *, max_chars: int, max_lines: int) -> list[str]:
        lines: list[str] = []
        for raw in text.splitlines():
            stripped = raw.strip()
            if not stripped:
                lines.append(" ")
                continue
            compact = re.sub(r"\s+", " ", stripped)
            while len(compact) > max_chars:
                lines.append(compact[:max_chars])
                compact = compact[max_chars:]
            lines.append(compact)
            if len(lines) >= max_lines:
                break
        return lines[:max_lines]

    @staticmethod
    def _format_evidence(chunks) -> str:
        lines: list[str] = []
        for chunk in chunks:
            snippet = " ".join(chunk.text.split())[:240]
            lines.append(
                f"- source_id={chunk.source_id}, chunk_id={chunk.chunk_id}, score={chunk.relevance_score:.2f}, snippet={snippet}"
            )
        return "\n".join(lines)

    @staticmethod
    def _format_history(history: list[dict]) -> str:
        if not history:
            return ""
        return "\n".join(
            f"{item.get('role', 'user')}: {' '.join(str(item.get('content') or '').split())[:260]}" for item in history[-10:]
        )

    @staticmethod
    def _format_personalization(record) -> str:
        if record is None:
            return ""
        lines = []
        if getattr(record, "job", None):
            lines.append(f"Job: {record.job}")
        if getattr(record, "sector_type", None):
            lines.append(f"Sector type: {record.sector_type}")
        if getattr(record, "institution", None):
            lines.append(f"Institution: {record.institution}")
        if getattr(record, "language_pref", None):
            lines.append(f"Language preference: {record.language_pref}")
        return "\n".join(lines)

    @staticmethod
    def _format_memory(memory: list[dict], memo: dict | None) -> str:
        lines = []
        if memo and memo.get("summary_short"):
            lines.append(f"Latest memo: {memo['summary_short']}")
        for item in memory[:8]:
            fact_type = item.get("fact_type")
            fact_value = item.get("fact_value")
            if fact_type and fact_value:
                lines.append(f"{fact_type}: {fact_value}")
        return "\n".join(lines)
