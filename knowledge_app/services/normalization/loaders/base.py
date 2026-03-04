"""
Base loader interface â€“ all concrete loaders implement this contract.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path

from knowledge_app.models.document import FileFormat, RawDocument


class BaseLoader(ABC):
    """Abstract base for all document loaders."""

    #: sub-classes declare which extension(s) they handle
    supported_formats: list[FileFormat] = []

    @abstractmethod
    def load(self, file_path: Path, ministry: str) -> RawDocument:
        """
        Extract raw text from *file_path*.
        Returns a :class:`RawDocument` â€“ no cleaning applied yet.
        """
        ...

    # ------------------------------------------------------------------
    # Shared helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _detect_document_type(file_path: Path) -> "DocumentType":  # noqa: F821
        """
        TXT files are always USE_CASE metadata files.
        Everything else (PDF / DOCX) is CONTENT.
        """
        from knowledge_app.models.document import DocumentType

        if file_path.suffix.lower() == ".txt":
            return DocumentType.USE_CASE
        return DocumentType.CONTENT

