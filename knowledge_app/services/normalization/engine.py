"""
Normalization Engine  (Module 3 of the Knowledge Engine Service)
â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•

Responsibility
â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
Take raw files (PDF / DOCX / TXT) from the ministries data directory,
clean them, detect their structure, and output fully normalised
:class:`~app.models.document.NormalizedDocument` objects that are
ready to be fed to the Chunking Engine (Module 5).

Special handling of USE_CASE files
â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
Each ministry folder contains one or more .txt files written by the
project team to describe *why* the sibling PDF/DOCX documents are
valuable and what RAG use-cases they support.  These files are:

  â€¢ Typed as  DocumentType.USE_CASE  (not CONTENT)
  â€¢ Parsed by  UseCaseParser  to extract per-document UseCaseLink objects
  â€¢ Stored alongside the normalised text so that the Retrieval & Ranking
    engines can use them as context enrichment during retrieval.

Pipeline per file
â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
  Load â†’ General Clean â†’ Arabic Clean â†’ Language Detect
       â†’ Structure Detect â†’ (Use-Case Parse if TXT) â†’ Assemble
"""

from __future__ import annotations

import hashlib
import logging
import time
from pathlib import Path

from knowledge_app.models.document import (
    DocumentType,
    FileFormat,
    Language,
    NormalizedDocument,
    NormalizationResult,
    RawDocument,
)
from knowledge_app.services.normalization.cleaners.arabic_cleaner import ArabicTextCleaner
from knowledge_app.services.normalization.cleaners.text_cleaner import GeneralTextCleaner
from knowledge_app.services.normalization.detectors.ministry_detector import MinistryDetector
from knowledge_app.services.normalization.detectors.structure_detector import StructureDetector
from knowledge_app.services.normalization.detectors.usecase_parser import UseCaseParser
from knowledge_app.services.normalization.loaders.docx_loader import DOCXLoader
from knowledge_app.services.normalization.loaders.pdf_loader import PDFLoader
from knowledge_app.services.normalization.loaders.txt_loader import TXTLoader

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Extension â†’ loader mapping
# ---------------------------------------------------------------------------
_LOADERS = {
    ".pdf": PDFLoader(),
    ".docx": DOCXLoader(),
    ".doc": DOCXLoader(),
    ".txt": TXTLoader(),
}


def _file_format(suffix: str) -> FileFormat:
    return {
        ".pdf": FileFormat.PDF,
        ".docx": FileFormat.DOCX,
        ".doc": FileFormat.DOCX,
        ".txt": FileFormat.TXT,
    }.get(suffix, FileFormat.UNKNOWN)


# ---------------------------------------------------------------------------
# NormalizationEngine
# ---------------------------------------------------------------------------


class NormalizationEngine:
    """
    Entry point for Module 3.

    Usage
    -----
    >>> engine = NormalizationEngine()
    >>> result = engine.normalize_directory(Path("docs/Minsitries Data/ministry of health"))
    >>> for doc in result.documents:
    ...     print(doc.doc_id, doc.document_type, len(doc.sections))
    """

    def __init__(
        self,
        *,
        strip_tashkeel: bool = True,
        normalise_alef: bool = True,
        max_chars: int = 500_000,
    ) -> None:
        self._general_cleaner = GeneralTextCleaner()
        self._arabic_cleaner = ArabicTextCleaner()
        self._structure_detector = StructureDetector()
        self._ministry_detector = MinistryDetector()
        self._usecase_parser = UseCaseParser()
        self._strip_tashkeel = strip_tashkeel
        self._normalise_alef = normalise_alef
        self._max_chars = max_chars

    # â”€â”€ Public: process an entire ministry directory â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    def normalize_directory(self, directory: Path) -> NormalizationResult:
        """
        Normalize every supported file in *directory* (non-recursive into sub-dirs).
        """
        start = time.time()
        directory = directory.resolve()
        ministry_name, ministry_slug = self._ministry_detector.detect(directory / "_placeholder")

        result = NormalizationResult(
            ministry=ministry_name,
            total_files=0,
            successful=0,
            failed=0,
        )

        supported_exts = set(_LOADERS.keys())
        files = [f for f in directory.iterdir() if f.is_file() and f.suffix.lower() in supported_exts]
        result.total_files = len(files)

        for file_path in sorted(files):
            try:
                doc = self.normalize_file(file_path)
                result.documents.append(doc)
                result.successful += 1
            except Exception as exc:
                logger.error("Failed to normalise %s: %s", file_path.name, exc)
                result.failed += 1
                result.errors.append({"file": str(file_path), "error": str(exc)})

        result.duration_seconds = round(time.time() - start, 3)
        return result

    def normalize_all_ministries(self, ministries_root: Path) -> list[NormalizationResult]:
        """
        Iterate every ministry sub-folder and normalise them all.
        Returns one NormalizationResult per ministry.
        """
        ministries_root = ministries_root.resolve()
        results: list[NormalizationResult] = []
        folders = [f for f in ministries_root.iterdir() if f.is_dir()]
        logger.info("Found %d ministry folders under %s", len(folders), ministries_root)

        for folder in sorted(folders):
            logger.info("Normalising ministry: %s", folder.name)
            r = self.normalize_directory(folder)
            results.append(r)
            logger.info(
                "  âœ“ %d/%d files  (%d failed)  %.2fs",
                r.successful, r.total_files, r.failed, r.duration_seconds,
            )

        return results

    # â”€â”€ Streaming generators (used by SSE endpoint for UI progress) â”€â”€â”€â”€â”€â”€

    def stream_directory(
        self,
        directory: Path,
        output_dir: "Path | None" = None,
    ) -> "Iterator[dict]":  # noqa: F821
        """
        Generator version of normalize_directory.
        Yields one dict per event so the SSE endpoint can push live updates:

          {"type": "start",  "ministry": str, "total": int}
          {"type": "file",   "file": str, "doc_type": str, "language": str,
                             "sections": int, "status": "ok"|"error", "error": str|None}
          {"type": "done",   "successful": int, "failed": int, "duration": float}

        If *output_dir* is given each NormalizedDocument is saved as
        ``<output_dir>/<ministry_folder>/<stem>.json``.
        """
        import json as _json
        from typing import Iterator  # noqa: F401 â€“ used only for the type hint above

        start = time.time()
        directory = directory.resolve()
        ministry_name, _ = self._ministry_detector.detect(directory / "_placeholder")

        supported_exts = set(_LOADERS.keys())
        files = sorted(f for f in directory.iterdir() if f.is_file() and f.suffix.lower() in supported_exts)

        # Prepare output folder for this ministry
        out_ministry_dir: "Path | None" = None
        if output_dir is not None:
            out_ministry_dir = Path(output_dir) / directory.name
            out_ministry_dir.mkdir(parents=True, exist_ok=True)

        yield {"type": "start", "ministry": ministry_name, "total": len(files)}

        successful = failed = 0
        for file_path in files:
            try:
                doc = self.normalize_file(file_path)
                successful += 1

                # Save JSON output if requested
                saved_path: "str | None" = None
                if out_ministry_dir is not None:
                    out_file = out_ministry_dir / (file_path.stem + ".json")
                    out_file.write_text(
                        _json.dumps(doc.model_dump(mode="json"), ensure_ascii=False, indent=2),
                        encoding="utf-8",
                    )
                    saved_path = str(out_file)

                yield {
                    "type": "file",
                    "file": file_path.name,
                    "doc_type": doc.document_type.value,
                    "language": doc.language.value,
                    "sections": len(doc.sections),
                    "clean_chars": doc.clean_char_count,
                    "use_case_links": len(doc.use_case_links),
                    "noise": round(doc.noise_ratio * 100, 1),
                    "warnings": doc.normalization_warnings,
                    "status": "ok",
                    "error": None,
                    "saved_to": saved_path,
                }
            except Exception as exc:
                failed += 1
                yield {
                    "type": "file",
                    "file": file_path.name,
                    "doc_type": "unknown",
                    "language": "unknown",
                    "sections": 0,
                    "clean_chars": 0,
                    "use_case_links": 0,
                    "noise": 0,
                    "warnings": [],
                    "status": "error",
                    "error": str(exc),
                    "saved_to": None,
                }

        yield {
            "type": "done",
            "successful": successful,
            "failed": failed,
            "duration": round(time.time() - start, 3),
        }

    def stream_all_ministries(
        self,
        ministries_root: Path,
        output_dir: "Path | None" = None,
    ) -> "Iterator[dict]":  # noqa: F821
        """
        Generator version of normalize_all_ministries.
        Yields the same events as stream_directory plus:

          {"type": "ministry_start", "ministry": str, "index": int, "total_ministries": int}
          {"type": "ministry_done",  "ministry": str, "successful": int, "failed": int}

        If *output_dir* is given the JSON files are saved under
        ``<output_dir>/<ministry_folder>/``.
        """
        ministries_root = ministries_root.resolve()
        folders = sorted(f for f in ministries_root.iterdir() if f.is_dir())
        total_ministries = len(folders)

        # First pass: count total files across all ministries for the overall bar
        supported_exts = set(_LOADERS.keys())
        total_files = sum(
            len([f for f in folder.iterdir() if f.is_file() and f.suffix.lower() in supported_exts])
            for folder in folders
        )

        yield {
            "type": "all_start",
            "total_ministries": total_ministries,
            "total_files": total_files,
        }

        for idx, folder in enumerate(folders):
            ministry_name, _ = self._ministry_detector.detect(folder / "_placeholder")
            yield {
                "type": "ministry_start",
                "ministry": ministry_name,
                "index": idx + 1,
                "total_ministries": total_ministries,
            }

            min_successful = min_failed = 0
            for event in self.stream_directory(folder, output_dir=output_dir):
                if event["type"] == "done":
                    min_successful = event["successful"]
                    min_failed = event["failed"]
                elif event["type"] == "start":
                    continue  # suppress inner start â€“ already sent ministry_start
                else:
                    yield event  # pass file events through

            yield {
                "type": "ministry_done",
                "ministry": ministry_name,
                "successful": min_successful,
                "failed": min_failed,
            }

        yield {"type": "all_done"}

    # â”€â”€ Public: process a single file â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    def normalize_file(self, file_path: Path) -> NormalizedDocument:
        """
        Full pipeline for a single file.
        """
        file_path = file_path.resolve()
        suffix = file_path.suffix.lower()
        loader = _LOADERS.get(suffix)

        if loader is None:
            raise ValueError(f"Unsupported file type: {suffix}")

        ministry_name, ministry_slug = self._ministry_detector.detect(file_path)

        # â”€â”€ 1. Load â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
        raw: RawDocument = loader.load(file_path, ministry_name)

        if len(raw.raw_text) > self._max_chars:
            logger.warning(
                "%s exceeds max_chars (%d), truncating.", file_path.name, self._max_chars
            )
            raw.raw_text = raw.raw_text[: self._max_chars]

        # â”€â”€ 2. General clean â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
        text = self._general_cleaner.clean(raw.raw_text)

        # â”€â”€ 3. Language detection â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
        language = GeneralTextCleaner.detect_language(text)

        # â”€â”€ 4. Arabic clean (if Arabic or Mixed) â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
        if language in (Language.ARABIC, Language.MIXED):
            text = self._arabic_cleaner.clean(
                text,
                strip_tashkeel=self._strip_tashkeel,
                normalise_alef=self._normalise_alef,
            )

        # â”€â”€ 5. Stable document ID â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
        doc_id = hashlib.sha256(str(file_path).encode()).hexdigest()[:16]

        # â”€â”€ 6. Structure detection â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
        sections = self._structure_detector.detect(doc_id, text, language)

        # â”€â”€ 7. Title inference â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
        title = self._infer_title(file_path, sections)

        # â”€â”€ 8. Use-case parsing (TXT files only) â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
        use_case_links = []
        if raw.document_type == DocumentType.USE_CASE:
            use_case_links = self._usecase_parser.parse(text)
            # Tag sections that are use-case blocks
            self._tag_usecase_sections(sections, use_case_links)

        # â”€â”€ 9. Noise ratio â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
        orig_len = len(raw.raw_text)
        clean_len = len(text)
        noise_ratio = round((orig_len - clean_len) / orig_len, 4) if orig_len else 0.0

        # â”€â”€ 10. Warnings â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
        warnings: list[str] = list(raw.extraction_errors)
        if clean_len < 50:
            warnings.append("Very short cleaned text â€“ document may be image-only.")
        if noise_ratio > 0.5:
            warnings.append(f"High noise ratio {noise_ratio:.0%} â€“ extraction may be poor.")

        return NormalizedDocument(
            doc_id=doc_id,
            source_path=f"{file_path.parent.name}/{file_path.name}",
            file_format=raw.file_format,
            document_type=raw.document_type,
            ministry=ministry_name,
            ministry_slug=ministry_slug,
            language=language,
            title=title,
            sections=sections,
            full_clean_text=text,
            use_case_links=use_case_links,
            original_char_count=orig_len,
            clean_char_count=clean_len,
            noise_ratio=noise_ratio,
            normalization_warnings=warnings,
            extra_metadata={
                "page_count": raw.page_count,
                "file_name": file_path.name,
            },
        )

    # â”€â”€ Private helpers â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    @staticmethod
    def _infer_title(file_path: Path, sections: list) -> str | None:
        """
        Try to get a title from:
        1. First H1 section in the document.
        2. The filename (strip leading numbers and underscores, decode).
        """
        for sec in sections:
            from knowledge_app.models.document import SectionType
            if sec.section_type == SectionType.HEADING_1 and sec.title:
                return sec.title

        # Derive from filename
        stem = file_path.stem
        # Strip leading numeric prefix like "0003_" or "0079_"
        stem = stem.lstrip("0123456789").lstrip("_-").strip()
        # Replace underscores with spaces
        stem = stem.replace("_", " ").replace("-", " ").strip()
        return stem if stem else file_path.stem

    @staticmethod
    def _tag_usecase_sections(sections: list, use_case_links: list) -> None:
        """
        After use-case parsing, go back through sections and tag any section
        whose text contains a referenced PDF filename with DOCUMENT_REFERENCE type,
        and store the referenced filename in section metadata.
        """
        from knowledge_app.models.document import SectionType

        for link in use_case_links:
            if not link.referenced_filename:
                continue
            for sec in sections:
                if link.referenced_filename in sec.text:
                    sec.section_type = SectionType.DOCUMENT_REFERENCE
                    sec.referenced_files.append(link.referenced_filename)
                    sec.metadata["use_cases"] = link.use_cases

