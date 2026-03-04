"""
General (language-agnostic) text cleaner.
Handles noise common to both Arabic and English extracted text:
  - Header / footer artefacts (page numbers, running headers)
  - Encoding garbage (replacement characters)
  - Control characters
  - Excessive blank lines
  - Hyphenated line breaks from PDF reflow
  - Leading/trailing whitespace per line
"""

from __future__ import annotations

import re
import unicodedata


class GeneralTextCleaner:
    """Removes structural noise that applies to any language."""

    # Control characters (except tab and newline)
    _CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b-\x0c\x0e-\x1f\x7f]")

    # Unicode replacement character
    _REPLACEMENT = re.compile(r"\ufffd")

    # CID font-encoding artefacts: (cid:648)  produced by pdfplumber on
    # PDFs with embedded fonts that lack a ToUnicode table.
    _CID_ARTIFACT = re.compile(r"\(cid:\d+\)")

    # Standalone page numbers: "12", "- 12 -", "Page 12", "ØµÙØ­Ø© 12"
    _PAGE_NUMBER = re.compile(
        r"(?m)^[\s]*(?:page|ØµÙØ­Ø©|Øµ)?\s*[\-â€“]?\s*\d{1,4}\s*[\-â€“]?\s*$",
        re.IGNORECASE,
    )

    # PDF copy artifact: lone single characters on their own line (very common
    # in Arabic RTL PDFs where each character is placed individually)
    _LONE_CHAR_LINE = re.compile(r"(?m)^[\u0600-\u06ff\w]{1}\s*$")

    # Hyphenated word wrap: word-\nnext â†’ wordnext
    _HYPHEN_BREAK = re.compile(r"(\w)-\n(\w)")

    # Lines that are overwhelmingly punctuation / symbols (header separators etc.)
    _JUNK_LINE = re.compile(r"(?m)^[\W_]{4,}$")

    # Consecutive blank lines â†’ at most two
    _MULTI_NEWLINE = re.compile(r"\n{3,}")

    # Trailing spaces on each line
    _TRAILING_SPACE = re.compile(r"[ \t]+$", re.MULTILINE)

    def clean(self, text: str) -> str:
        """Run the full general cleaning pipeline."""
        if not text:
            return text

        # 1. Control chars, replacement chars, CID artefacts
        text = self._CONTROL_CHARS.sub("", text)
        text = self._REPLACEMENT.sub("", text)
        text = self._CID_ARTIFACT.sub("", text)

        # 2. Fix hyphenated line breaks
        text = self._HYPHEN_BREAK.sub(r"\1\2", text)

        # 3. Strip lone page numbers
        text = self._PAGE_NUMBER.sub("", text)

        # 4. Remove junk separator lines
        text = self._JUNK_LINE.sub("", text)

        # 5. Remove lone single-character lines (PDF artefact)
        text = self._LONE_CHAR_LINE.sub("", text)

        # 6. Trailing whitespace
        text = self._TRAILING_SPACE.sub("", text)

        # 7. Collapse excessive blank lines
        text = self._MULTI_NEWLINE.sub("\n\n", text)

        return text.strip()

    @staticmethod
    def detect_language(text: str) -> "Language":  # noqa: F821
        """
        Fast heuristic: count Arabic vs Latin characters.
        Returns Language enum value.
        """
        from knowledge_app.models.document import Language

        if not text:
            return Language.UNKNOWN

        arabic = sum(1 for c in text if "\u0600" <= c <= "\u06ff")
        latin = sum(1 for c in text if c.isalpha() and c.isascii())
        total = arabic + latin

        if total == 0:
            return Language.UNKNOWN
        ar_ratio = arabic / total
        if ar_ratio > 0.75:
            return Language.ARABIC
        if ar_ratio < 0.25:
            return Language.ENGLISH
        return Language.MIXED

