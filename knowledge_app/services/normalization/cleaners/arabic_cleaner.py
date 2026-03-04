"""
Arabic text cleaner.
Handles:
  - Unicode normalization (NFC → consistent code points)
  - Arabic-specific letter normalization (Alef forms, Teh Marbuta, etc.)
  - Removal of Tatweel (kashida) used for text stretching
  - Diacritic (tashkeel) stripping
  - Arabic punctuation normalisation
  - RTL/LTR marks and zero-width characters
  - Repeated punctuation collapsing
"""

from __future__ import annotations

import re
import unicodedata


class ArabicTextCleaner:
    """Cleans Arabic text while preserving its semantic content."""

    # ── Arabic-specific regexes ──────────────────────────────────────────

    # Tashkeel (diacritics) – Fatha, Damma, Kasra, Shadda, Sukun, etc.
    _TASHKEEL = re.compile(
        r"[\u0610-\u061A\u064B-\u065F\u0670\u06D6-\u06DC\u06DF-\u06E4\u06E7\u06E8\u06EA-\u06ED]"
    )

    # Tatweel / Kashida: ـ  U+0640
    _TATWEEL = re.compile(r"\u0640")

    # Alef variants (including with hamza above/below, madda) → bare Alef
    _ALEF_NORMALISE = re.compile(r"[إأآٱ]")

    # Teh Marbuta → Heh
    _TEH_MARBUTA = re.compile(r"ة")

    # Zero-width and directional markers
    _ZERO_WIDTH = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff]")

    # Consecutive whitespace (keep single space / normalise newlines)
    _MULTI_SPACE = re.compile(r"[ \t]{2,}")
    _MULTI_NEWLINE = re.compile(r"\n{3,}")

    # Repeated punctuation: ...... → …
    _REPEATED_DOTS = re.compile(r"\.{3,}")
    _REPEATED_DASH = re.compile(r"-{3,}")

    # Ligature / glyph-mapping artefacts in Arabic PDFs:
    # Characters that are alphabetic but belong to obscure Unicode blocks
    # (IPA, Latin Extended-B/C, Hebrew, Syriac range used as Arabic ligatures).
    # In a predominantly Arabic document these are noise.
    _FONT_ARTEFACTS = re.compile(
        r"[\u0250-\u02af"   # IPA extensions
        r"\u1d00-\u1d7f"   # Phonetic extensions
        r"\u0590-\u05ff"   # Hebrew
        r"\u0700-\u074f"   # Syriac
        r"\uf000-\uf8ff"   # Private use area (common Arabic ligature mis-map)
        r"\ufb00-\ufb4f"   # Alphabetic Presentation Forms (Latin ligatures)
        r"\ue000-\uefff]"  # Private Use Area
    )

    # Arabic-Indic numerals → Western Arabic numerals
    _AR_INDIC_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")

    # ── Public API ───────────────────────────────────────────────────────

    def clean(self, text: str, *, strip_tashkeel: bool = True, normalise_alef: bool = True) -> str:
        """
        Apply the full Arabic cleaning pipeline.

        Parameters
        ----------
        text:
            Raw text extracted from document.
        strip_tashkeel:
            Remove diacritics (recommended for RAG – they add noise).
        normalise_alef:
            Normalise all Alef variants to bare Alef (recommended).
        """
        if not text:
            return text

        # 1. Unicode normalization
        text = unicodedata.normalize("NFC", text)

        # 2. Zero-width & directional characters
        text = self._ZERO_WIDTH.sub("", text)

        # 3. Ligature / glyph mis-mapping artefacts
        text = self._FONT_ARTEFACTS.sub("", text)

        # 4. Tatweel
        text = self._TATWEEL.sub("", text)

        # 4. Tashkeel (optional)
        if strip_tashkeel:
            text = self._TASHKEEL.sub("", text)

        # 5. Alef normalisation (optional)
        if normalise_alef:
            text = self._ALEF_NORMALISE.sub("ا", text)

        # 6. Teh Marbuta → Heh  (helps matching مدرسة / مدرسه)
        text = self._TEH_MARBUTA.sub("ه", text)

        # 7. Arabic-Indic digits → ASCII digits
        text = text.translate(self._AR_INDIC_DIGITS)

        # 8. Repeated punctuation
        text = self._REPEATED_DOTS.sub("...", text)
        text = self._REPEATED_DASH.sub("---", text)

        # 9. Whitespace
        text = self._MULTI_SPACE.sub(" ", text)
        text = self._MULTI_NEWLINE.sub("\n\n", text)

        return text.strip()
