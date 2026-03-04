"""
SemanticSplitter â€” Module 5 core algorithm.

Algorithm
â”€â”€â”€â”€â”€â”€â”€â”€â”€
1.  Segment text into sentences using BaseSplitter.split_sentences()
2.  Embed each sentence with the MiniLM multilingual model (120MB, Arabic-capable)
3.  Compute cosine similarity between consecutive sentence embeddings
4.  Apply a sliding-window smoother to avoid splitting on isolated noise dips
5.  Split where the smoothed similarity drops below the configured threshold
    â†’ Each resulting group of sentences is a "semantic chunk"
6.  Safety net: if any semantic chunk exceeds max_tokens, recursively apply
    BaseSplitter.split_by_tokens() (hard token-cap split)
7.  Overlap stitcher: prepend the last N tokens of the previous chunk to the
    start of the current chunk (sets overlap prefix directly in the text;
    the ChunkingEngine records overlap_tokens_prev separately for metadata)

Fallback
â”€â”€â”€â”€â”€â”€â”€â”€
If sentence-transformers is not installed or the model download fails,
the splitter degrades to pure token-based packing without semantic signals.
The `semantic_score` field on each chunk will be None in fallback mode.
"""

from __future__ import annotations

import logging
import threading
from typing import Any

import numpy as np

from knowledge_app.core.config import settings
from knowledge_app.services.chunking.splitters.base import BaseSplitter

logger = logging.getLogger(__name__)

# â”€â”€ Lazy model loader (thread-safe singleton) â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

_model_lock = threading.Lock()
_model: Any = None  # SentenceTransformer instance or None (fallback)
_model_attempted = False


def _get_model() -> Any:
    """Load (or return cached) the sentence embedding model."""
    global _model, _model_attempted
    if _model_attempted:
        return _model
    with _model_lock:
        if _model_attempted:
            return _model
        _model_attempted = True
        try:
            from sentence_transformers import SentenceTransformer  # noqa: PLC0415
            logger.info("Loading semantic chunking model: %s", settings.semantic_model)
            _model = SentenceTransformer(settings.semantic_model)
            logger.info("Semantic model loaded.")
        except Exception as exc:
            logger.warning(
                "sentence-transformers unavailable (%s); "
                "falling back to token-based chunking.",
                exc,
            )
            _model = None
    return _model


# â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€


class SemanticSplitter(BaseSplitter):
    """
    Hybrid semantic + token-cap text splitter.

    Parameters
    ----------
    threshold:
        Cosine similarity value below which a sentence-boundary is treated
        as a semantic split point.  Lower = fewer, larger chunks.
        Higher = more, smaller chunks.  Default: ``settings.chunk_semantic_threshold``
    window:
        Number of sentences to average on each side when smoothing the
        similarity curve.  Higher values ignore short topic detours.
        Default: ``settings.chunk_semantic_window``
    """

    def __init__(
        self,
        threshold: float | None = None,
        window: int | None = None,
        min_tokens: int | None = None,
    ) -> None:
        super().__init__()
        self.threshold  = threshold  if threshold  is not None else settings.chunk_semantic_threshold
        self.window     = window     if window     is not None else settings.chunk_semantic_window
        self.min_tokens = min_tokens if min_tokens is not None else settings.chunk_min_tokens

    # â”€â”€ Public split interface â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    def split(
        self,
        text: str,
        max_tokens: int = 512,
        overlap_tokens: int = 75,
    ) -> list[str]:
        """
        Split *text* into semantic chunks capped at *max_tokens*.
        Returns plain text strings; overlap is embedded in the text itself.
        """
        text = text.strip()
        if not text:
            return []

        # If the whole text fits in one chunk, no work needed
        if self.count_tokens(text) <= max_tokens:
            return [text]

        sentences = self.split_sentences(text)
        if len(sentences) <= 1:
            return self.split_by_tokens(text, max_tokens)

        # Attempt semantic splits first
        model = _get_model()
        if model is not None:
            groups = self._semantic_groups(sentences, model)
        else:
            # Fallback: treat the whole text as one group, token-split later
            groups = [sentences]

        # Pack groups into chunks, enforcing the token cap
        raw_chunks = self._pack_groups(groups, max_tokens)

        # Apply overlap stitching
        return self._stitch_overlap(raw_chunks, overlap_tokens)

    def split_with_scores(
        self,
        text: str,
        max_tokens: int = 512,
        overlap_tokens: int = 75,
    ) -> list[tuple[str, float | None]]:
        """
        Same as split() but also returns the semantic_score for each chunk.

        Returns
        -------
        list of (chunk_text, semantic_score)
        semantic_score is the cosine similarity drop that caused the split
        *before* this chunk (None for the first chunk and for fallback mode).
        """
        text = text.strip()
        if not text:
            return []

        if self.count_tokens(text) <= max_tokens:
            return [(text, None)]

        sentences = self.split_sentences(text)
        if len(sentences) <= 1:
            return [(c, None) for c in self.split_by_tokens(text, max_tokens)]

        model = _get_model()
        scores_per_group: list[float | None] = []

        if model is not None:
            groups, split_scores = self._semantic_groups_with_scores(sentences, model)
            scores_per_group = split_scores
        else:
            groups = [sentences]
            scores_per_group = [None]

        raw_chunks = self._pack_groups(groups, max_tokens)

        # Map pack-split chunks back to scores
        # (packing can further split groups â€” those sub-splits get None score)
        final_scored: list[tuple[str, float | None]] = []
        group_idx = 0
        for i, chunk in enumerate(self._stitch_overlap(raw_chunks, overlap_tokens)):
            score = scores_per_group[group_idx] if group_idx < len(scores_per_group) else None
            final_scored.append((chunk, score if i > 0 else None))
            group_idx += 1
        return final_scored

    # â”€â”€ Semantic grouping â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    def _semantic_groups(
        self,
        sentences: list[str],
        model: Any,
    ) -> list[list[str]]:
        groups, _ = self._semantic_groups_with_scores(sentences, model)
        return groups

    def _semantic_groups_with_scores(
        self,
        sentences: list[str],
        model: Any,
    ) -> tuple[list[list[str]], list[float | None]]:
        """
        Embed sentences, smooth the similarity curve, find split points.
        Returns (groups, split_scores).
        split_scores[i] is the similarity score that caused the split
        before group[i] (None for group[0]).
        """
        # Embed all sentences in one batched call
        try:
            embeddings = model.encode(sentences, show_progress_bar=False, normalize_embeddings=True)
        except Exception as exc:
            logger.warning("Embedding failed: %s â€” falling back to single group.", exc)
            return [sentences], [None]

        n = len(sentences)
        if n < 2:
            return [sentences], [None]

        # Raw cosine similarities between adjacent sentences
        # (embeddings are L2-normalised so cosine = dot product)
        raw_sims = [
            float(np.dot(embeddings[i], embeddings[i + 1]))
            for i in range(n - 1)
        ]

        # Sliding-window smoothing to reduce noise
        smoothed = self._smooth(raw_sims, self.window)

        # Find split indices where similarity drops below threshold
        groups: list[list[str]] = []
        split_scores: list[float | None] = [None]  # first group has no predecessor
        current: list[str] = [sentences[0]]

        for i, sim in enumerate(smoothed):
            if sim < self.threshold:
                groups.append(current)
                split_scores.append(round(float(sim), 4))
                current = [sentences[i + 1]]
            else:
                current.append(sentences[i + 1])

        groups.append(current)
        return groups, split_scores

    # â”€â”€ Token-cap packing â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    def _pack_groups(
        self,
        groups: list[list[str]],
        max_tokens: int,
    ) -> list[str]:
        """
        Join each group's sentences, then enforce the token cap.
        Oversized groups are recursively hard-split at the token level.
        """
        chunked: list[str] = []
        min_tokens = self.min_tokens

        for group in groups:
            text = " ".join(group).strip()
            if not text:
                continue

            tok = self.count_tokens(text)

            if tok <= max_tokens:
                # Micro-chunk merging: absorb into previous if too short
                if tok < min_tokens and chunked:
                    merged = chunked[-1] + " " + text
                    if self.count_tokens(merged) <= max_tokens:
                        chunked[-1] = merged
                        continue
                chunked.append(text)
            else:
                # Recursive hard split
                sub_chunks = self.split_by_tokens(text, max_tokens)
                for sc in sub_chunks:
                    sc = sc.strip()
                    if not sc:
                        continue
                    sc_tok = self.count_tokens(sc)
                    if sc_tok < min_tokens and chunked:
                        merged = chunked[-1] + " " + sc
                        if self.count_tokens(merged) <= max_tokens:
                            chunked[-1] = merged
                            continue
                    chunked.append(sc)

        return chunked

    # â”€â”€ Overlap stitcher â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    def _stitch_overlap(
        self,
        chunks: list[str],
        overlap_tokens: int,
    ) -> list[str]:
        """
        Prepend the last *overlap_tokens* tokens of chunk[i-1] to chunk[i].
        The overlap prefix is separated from the main text by a sentinel
        newline so downstream code can identify it if needed.
        """
        if overlap_tokens <= 0 or len(chunks) <= 1:
            return chunks

        result = [chunks[0]]
        for i in range(1, len(chunks)):
            prev_ids = self.encode(chunks[i - 1])
            if len(prev_ids) > overlap_tokens:
                tail_ids = prev_ids[-overlap_tokens:]
                tail = self.decode_tokens(tail_ids, chunks[i - 1])
            else:
                tail = chunks[i - 1]
            result.append(tail + "\n" + chunks[i])
        return result

    # â”€â”€ Similarity smoothing â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    @staticmethod
    def _smooth(sims: list[float], window: int) -> list[float]:
        """
        Apply a simple sliding-window mean to the similarity sequence.
        This dampens single-sentence noise spikes.
        """
        if window <= 0:
            return sims
        smoothed = []
        n = len(sims)
        for i in range(n):
            lo = max(0, i - window)
            hi = min(n, i + window + 1)
            smoothed.append(float(np.mean(sims[lo:hi])))
        return smoothed

