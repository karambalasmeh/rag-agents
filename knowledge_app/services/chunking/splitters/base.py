"""
BaseSplitter â€” shared tokenizer and text utilities used by all splitters.

Token counting strategy
â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
1. Try tiktoken (cl100k_base) â€” accurate, language-agnostic, fast
2. Fallback: len(text) / chars_per_token  â€” lightweight approximation
   Arabic chars are typically ~1.5 bytes each; mixed Arabic+English averages
   out to ~3.5 chars per BPE token, which is the default config value.
"""

from __future__ import annotations

import re
from abc import ABC, abstractmethod

from knowledge_app.core.config import settings


class BaseSplitter(ABC):
    """
    Abstract base for all text splitters.

    Subclasses implement :meth:`split` which takes a list of paragraphs
    (already-segmented strings) and returns them packed into token-capped
    slots with optional overlap.
    """

    # â”€â”€ Sentence boundary patterns â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
    # Arabic sentence terminators: full stop, question mark, exclamation
    _AR_SENT_RE = re.compile(r"(?<=[.ØŸ!Û”\n])\s+")
    # English sentence terminators: period/excl/question not inside numbers
    _EN_SENT_RE = re.compile(r"(?<=[.!?])\s+(?=[A-Z\u0600-\u06FF])")
    # Newline-based splitting (most reliable for structured docs)
    _NL_RE = re.compile(r"\n{2,}")

    def __init__(self) -> None:
        self._tiktoken_enc = self._load_tiktoken()

    # â”€â”€ Tokenizer â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    @staticmethod
    def _load_tiktoken():
        try:
            import tiktoken
            return tiktoken.get_encoding("cl100k_base")
        except Exception:
            return None

    def count_tokens(self, text: str) -> int:
        """Return the token count for *text*."""
        if self._tiktoken_enc is not None:
            return len(self._tiktoken_enc.encode(text))
        # Fallback: char-based approximation
        return max(1, round(len(text) / settings.chars_per_token))

    def encode(self, text: str) -> list[int]:
        """Return token IDs (needed for precise overlap slicing)."""
        if self._tiktoken_enc is not None:
            return self._tiktoken_enc.encode(text)
        # Fallback: treat each 'token' as a fixed-width char slice
        w = max(1, round(settings.chars_per_token))
        return list(range(0, len(text), w))

    def decode_tokens(self, token_ids: list[int], source_text: str) -> str:
        """Decode a slice of token IDs back into text."""
        if self._tiktoken_enc is not None:
            try:
                return self._tiktoken_enc.decode(token_ids)
            except Exception:
                pass
        # Fallback: slice source text by char
        w = max(1, round(settings.chars_per_token))
        start = token_ids[0] if token_ids else 0
        end = token_ids[-1] + w if token_ids else 0
        return source_text[start:min(end, len(source_text))]

    # â”€â”€ Sentence segmentation â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    def split_sentences(self, text: str) -> list[str]:
        """
        Split *text* into a flat list of sentences/lines.

        Strategy (in order):
        1. Split on double newlines (paragraph break) â€” most reliable boundary
           in structured government/policy documents.
        2. Within each paragraph, split on Arabic terminators and English terminators.
        3. Strip and discard blank fragments.
        """
        paragraphs = self._NL_RE.split(text)
        sentences: list[str] = []
        for para in paragraphs:
            para = para.strip()
            if not para:
                continue
            # Try sentence-level split inside paragraph
            parts = self._AR_SENT_RE.split(para)
            if len(parts) == 1:
                parts = self._EN_SENT_RE.split(para)
            for p in parts:
                p = p.strip()
                if p:
                    sentences.append(p)
        return sentences if sentences else [text.strip()]

    # â”€â”€ Word-level last-resort splitting â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    def split_by_tokens(self, text: str, max_tokens: int) -> list[str]:
        """
        Hard-split *text* into slices of at most *max_tokens* tokens.
        Used as the last resort when a single sentence exceeds the limit.
        """
        if self._tiktoken_enc is not None:
            ids = self._tiktoken_enc.encode(text)
            chunks = []
            for i in range(0, len(ids), max_tokens):
                slice_ids = ids[i: i + max_tokens]
                try:
                    chunks.append(self._tiktoken_enc.decode(slice_ids))
                except Exception:
                    # Decode may fail mid-multibyte â€” fall back to word split
                    pass
            if chunks:
                return chunks
        # Fallback: split on whitespace
        words = text.split()
        w = max(1, round(settings.chars_per_token))
        slices, buf = [], []
        buf_tok = 0
        for word in words:
            wt = max(1, round(len(word) / w))
            if buf_tok + wt > max_tokens and buf:
                slices.append(" ".join(buf))
                buf, buf_tok = [], 0
            buf.append(word)
            buf_tok += wt
        if buf:
            slices.append(" ".join(buf))
        return slices or [text]

    # â”€â”€ Abstract interface â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    @abstractmethod
    def split(
        self,
        text: str,
        max_tokens: int,
        overlap_tokens: int,
    ) -> list[str]:
        """
        Split *text* into a list of text slices, each â‰¤ *max_tokens*.
        Adjacent slices must share *overlap_tokens* tokens at their boundary.
        """

