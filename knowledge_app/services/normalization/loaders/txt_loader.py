"""
TXT Loader â€“ reads plain-text use-case files.
These files are always typed DocumentType.USE_CASE because in this project
every .txt file is a human-authored "why this document matters" annotation
written by the team for each ministry folder.
"""

from __future__ import annotations

import logging
from pathlib import Path

from knowledge_app.models.document import DocumentType, FileFormat, RawDocument
from knowledge_app.services.normalization.loaders.base import BaseLoader

logger = logging.getLogger(__name__)


class TXTLoader(BaseLoader):
    supported_formats = [FileFormat.TXT]

    # Encodings to try in order
    _ENCODINGS = ("utf-8", "utf-8-sig", "cp1256", "iso-8859-6", "latin-1")

    def load(self, file_path: Path, ministry: str) -> RawDocument:
        errors: list[str] = []
        raw_text = ""

        for enc in self._ENCODINGS:
            try:
                raw_text = file_path.read_text(encoding=enc)
                break
            except (UnicodeDecodeError, LookupError):
                continue
            except Exception as e:
                errors.append(str(e))
                break

        if not raw_text:
            errors.append("Could not decode file with any attempted encoding.")
            logger.warning("TXTLoader: empty result for %s", file_path.name)

        return RawDocument(
            source_path=f"{file_path.parent.name}/{file_path.name}",
            file_format=FileFormat.TXT,
            # TXT files are ALWAYS use-case annotations in this project
            document_type=DocumentType.USE_CASE,
            ministry=ministry,
            raw_text=raw_text,
            extraction_errors=errors,
        )

