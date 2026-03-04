"""
PDF Loader â€“ extracts text from PDFs using pdfplumber (primary)
with PyMuPDF (fitz) as a fallback for scanned or complex layouts.
Handles Arabic RTL text correctly.
"""

from __future__ import annotations

import logging
from pathlib import Path

from knowledge_app.models.document import FileFormat, RawDocument
from knowledge_app.services.normalization.loaders.base import BaseLoader

logger = logging.getLogger(__name__)


class PDFLoader(BaseLoader):
    supported_formats = [FileFormat.PDF]

    def load(self, file_path: Path, ministry: str) -> RawDocument:
        errors: list[str] = []
        raw_text = ""
        page_count: int | None = None

        # â”€â”€ Primary: PyMuPDF (better Arabic RTL + Unicode support) â”€â”€â”€â”€â”€â”€â”€
        try:
            import fitz  # PyMuPDF

            fitz_doc = fitz.open(str(file_path))
            page_count = len(fitz_doc)
            pages_text: list[str] = []
            for page in fitz_doc:
                # "blocks" mode preserves reading order for RTL text
                blocks = page.get_text("blocks")  # list of (x0,y0,x1,y1,text,...)
                # Sort blocks top-to-bottom; PyMuPDF returns them in logical order
                block_texts = [b[4] for b in sorted(blocks, key=lambda b: (b[1], b[0])) if b[4].strip()]
                if block_texts:
                    pages_text.append("\n".join(block_texts))
            fitz_doc.close()
            raw_text = "\n\n".join(pages_text)
        except Exception as e:
            logger.warning("PyMuPDF failed for %s: %s â€“ trying pdfplumber", file_path.name, e)
            errors.append(f"PyMuPDF: {e}")

        # â”€â”€ Fallback: pdfplumber â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
        if not raw_text.strip():
            try:
                import pdfplumber

                with pdfplumber.open(str(file_path)) as pdf:
                    page_count = len(pdf.pages)
                    pages_text = []
                    for page in pdf.pages:
                        text = page.extract_text(x_tolerance=2, y_tolerance=2)
                        if text:
                            pages_text.append(text)
                    raw_text = "\n\n".join(pages_text)
            except Exception as e:
                logger.error("pdfplumber also failed for %s: %s", file_path.name, e)
                errors.append(f"pdfplumber: {e}")

        if not raw_text.strip():
            errors.append("No text could be extracted â€“ file may be image-only or corrupted.")

        return RawDocument(
            source_path=f"{file_path.parent.name}/{file_path.name}",
            file_format=FileFormat.PDF,
            document_type=self._detect_document_type(file_path),
            ministry=ministry,
            raw_text=raw_text,
            page_count=page_count,
            extraction_errors=errors,
        )

