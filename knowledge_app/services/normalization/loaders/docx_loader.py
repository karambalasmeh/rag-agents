"""
DOCX Loader â€“ extracts text from Word documents using python-docx.
Preserves paragraph structure and heading styles where available.
"""

from __future__ import annotations

import logging
from pathlib import Path

from knowledge_app.models.document import FileFormat, RawDocument
from knowledge_app.services.normalization.loaders.base import BaseLoader

logger = logging.getLogger(__name__)


class DOCXLoader(BaseLoader):
    supported_formats = [FileFormat.DOCX]

    def load(self, file_path: Path, ministry: str) -> RawDocument:
        errors: list[str] = []
        raw_text = ""
        try:
            from docx import Document
            from docx.oxml.ns import qn

            doc = Document(str(file_path))
            lines: list[str] = []

            for para in doc.paragraphs:
                text = para.text.strip()
                if not text:
                    continue
                style = para.style.name if para.style else ""
                # Prefix headings with markdown-style markers so the
                # structure detector can pick them up consistently.
                if "Heading 1" in style:
                    lines.append(f"# {text}")
                elif "Heading 2" in style:
                    lines.append(f"## {text}")
                elif "Heading 3" in style:
                    lines.append(f"### {text}")
                else:
                    lines.append(text)

            # Also extract tables
            for table in doc.tables:
                for row in table.rows:
                    cells = [cell.text.strip() for cell in row.cells if cell.text.strip()]
                    if cells:
                        lines.append(" | ".join(cells))

            raw_text = "\n\n".join(lines)
        except Exception as e:
            logger.error("DOCX extraction failed for %s: %s", file_path.name, e)
            errors.append(str(e))

        return RawDocument(
            source_path=f"{file_path.parent.name}/{file_path.name}",
            file_format=FileFormat.DOCX,
            document_type=self._detect_document_type(file_path),
            ministry=ministry,
            raw_text=raw_text,
            extraction_errors=errors,
        )

