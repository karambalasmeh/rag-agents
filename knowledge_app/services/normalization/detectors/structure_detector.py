"""
Structure Detector.

Converts a flat cleaned string into a list of :class:`DocumentSection` objects
by applying heuristics appropriate for Arabic and English government documents.

Detection hierarchy
â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
1. Markdown headings injected by the DOCX loader (# / ## / ###)
2. Arabic numbered headings  Ø£ÙˆÙ„Ø§Ù‹ / Ø«Ø§Ù†ÙŠØ§Ù‹ / Ø«Ø§Ù„Ø«Ø§Ù‹ â€¦
3. English/Arabic numbered sections  ã€Œ1.ã€ã€Œ1.1ã€ã€ŒØ£.ã€ã€Œ(1)ã€
4. ALL-CAPS or bold-look lines (heuristic for PDF headings)
5. Bullet / list items  (â€¢  -  *  â€“  â—  â—‹  â–ª  â– )
6. Everything else â†’ paragraph
"""

from __future__ import annotations

import hashlib
import re

from knowledge_app.models.document import DocumentSection, Language, SectionType


class StructureDetector:

    # â”€â”€ Heading patterns â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    # Markdown (injected by DOCX loader)
    _MD_H1 = re.compile(r"^# (.+)$")
    _MD_H2 = re.compile(r"^## (.+)$")
    _MD_H3 = re.compile(r"^### (.+)$")

    # Arabic ordinal headings:  Ø£ÙˆÙ„Ø§Ù‹ â€“ Ø«Ø§Ù†ÙŠØ§Ù‹ â€“ Ø«Ø§Ù„Ø«Ø§Ù‹ â€¦
    _AR_ORDINAL = re.compile(
        r"^(Ø£ÙˆÙ„Ø§Ù‹|Ø«Ø§Ù†ÙŠØ§Ù‹|Ø«Ø§Ù„Ø«Ø§Ù‹|Ø±Ø§Ø¨Ø¹Ø§Ù‹|Ø®Ø§Ù…Ø³Ø§Ù‹|Ø³Ø§Ø¯Ø³Ø§Ù‹|Ø³Ø§Ø¨Ø¹Ø§Ù‹|Ø«Ø§Ù…Ù†Ø§Ù‹|ØªØ§Ø³Ø¹Ø§Ù‹|Ø¹Ø§Ø´Ø±Ø§Ù‹)[:\s]"
    )

    # Numeric section: "1." "1.1" "1.1.1" "Article 3" "Ø§Ù„Ù…Ø§Ø¯Ø© 3" "Ø§Ù„Ø¨Ù†Ø¯ 4"
    # Note: Ø§Ù„Ù…Ø§Ø¯Ù‡ (with Ù‡) is the common OCR variant of Ø§Ù„Ù…Ø§Ø¯Ø© (with Ø©) in Arabic PDFs.
    # \s* (not \s+) because OCR often omits the space: "Ø§Ù„Ù…Ø§Ø¯Ù‡1" vs "Ø§Ù„Ù…Ø§Ø¯Ø© 1"
    # The dot after a bare number is REQUIRED so values like "35 Ù…Ù†" don't match.
    _NUMERIC_H = re.compile(
        r"^(?:(?:Ø§Ù„Ù…Ø§Ø¯Ø©|Ø§Ù„Ù…Ø§Ø¯Ù‡|Ø§Ù„Ø¨Ù†Ø¯|Ø§Ù„ÙØµÙ„|Ø§Ù„Ø¨Ø§Ø¨|Ø§Ù„Ù‚Ø³Ù…|Article|Section|Chapter)\s*\d+|"
        r"\d{1,2}(?:\.\d{1,2}){0,2}\.\s+\S)"
    )

    # Lettered Arabic: Ø£. Ø¨. Ø¬.
    _AR_LETTER_H = re.compile(r"^[Ø£-ÙŠ]\.\s+\S")

    # All-caps English heading heuristic (â‰¥ 3 words, no sentence punctuation)
    _ALLCAPS_EN = re.compile(r"^[A-Z][A-Z\s\d\-/]{8,}$")

    # Bullet characters
    _BULLET = re.compile(r"^[\u2022\u2023\u25aa\u25ab\u25cf\u25cb\u25a0\u25a1\-\*\u2013\u2014]\s")

    # â”€â”€ Public API â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    def detect(self, doc_id: str, clean_text: str, language: Language) -> list[DocumentSection]:
        """
        Split *clean_text* into structured sections.
        """
        lines = clean_text.splitlines()
        sections: list[DocumentSection] = []
        buffer: list[str] = []
        order = 0

        def flush_buffer(section_type: SectionType, title: str | None, level: int) -> None:
            nonlocal order
            body = "\n".join(buffer).strip()
            buffer.clear()
            if not body:
                return
            sec = DocumentSection(
                section_id=f"{doc_id}_s{order:04d}",
                section_type=section_type,
                title=title,
                text=body,
                level=level,
                order=order,
                language=language,
            )
            sections.append(sec)
            order += 1

        for line in lines:
            stripped = line.strip()
            if not stripped:
                continue

            # â”€â”€ Markdown headings â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
            if m := self._MD_H1.match(stripped):
                flush_buffer(SectionType.PARAGRAPH, None, 0)
                sections.append(DocumentSection(
                    section_id=f"{doc_id}_s{order:04d}",
                    section_type=SectionType.HEADING_1,
                    title=m.group(1),
                    text=m.group(1),
                    level=1, order=order, language=language,
                ))
                order += 1
                continue
            if m := self._MD_H2.match(stripped):
                flush_buffer(SectionType.PARAGRAPH, None, 0)
                sections.append(DocumentSection(
                    section_id=f"{doc_id}_s{order:04d}",
                    section_type=SectionType.HEADING_2,
                    title=m.group(1),
                    text=m.group(1),
                    level=2, order=order, language=language,
                ))
                order += 1
                continue
            if m := self._MD_H3.match(stripped):
                flush_buffer(SectionType.PARAGRAPH, None, 0)
                sections.append(DocumentSection(
                    section_id=f"{doc_id}_s{order:04d}",
                    section_type=SectionType.HEADING_3,
                    title=m.group(1),
                    text=m.group(1),
                    level=3, order=order, language=language,
                ))
                order += 1
                continue

            # â”€â”€ Arabic ordinal heading â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
            if self._AR_ORDINAL.match(stripped):
                flush_buffer(SectionType.PARAGRAPH, None, 0)
                sections.append(DocumentSection(
                    section_id=f"{doc_id}_s{order:04d}",
                    section_type=SectionType.HEADING_2,
                    title=stripped,
                    text=stripped,
                    level=2, order=order, language=language,
                ))
                order += 1
                continue

            # â”€â”€ Numeric section heading â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
            if self._NUMERIC_H.match(stripped) and len(stripped) < 120:
                flush_buffer(SectionType.PARAGRAPH, None, 0)
                depth = stripped.count(".") if stripped[0].isdigit() else 1
                stype = (
                    SectionType.HEADING_1 if depth == 1
                    else SectionType.HEADING_2 if depth == 2
                    else SectionType.HEADING_3
                )
                sections.append(DocumentSection(
                    section_id=f"{doc_id}_s{order:04d}",
                    section_type=stype,
                    title=stripped,
                    text=stripped,
                    level=depth, order=order, language=language,
                ))
                order += 1
                continue

            # â”€â”€ Arabic lettered heading â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
            if self._AR_LETTER_H.match(stripped) and len(stripped) < 100:
                flush_buffer(SectionType.PARAGRAPH, None, 0)
                sections.append(DocumentSection(
                    section_id=f"{doc_id}_s{order:04d}",
                    section_type=SectionType.HEADING_3,
                    title=stripped,
                    text=stripped,
                    level=3, order=order, language=language,
                ))
                order += 1
                continue

            # â”€â”€ All-caps English heading â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
            if language in (Language.ENGLISH, Language.MIXED) and self._ALLCAPS_EN.match(stripped):
                flush_buffer(SectionType.PARAGRAPH, None, 0)
                sections.append(DocumentSection(
                    section_id=f"{doc_id}_s{order:04d}",
                    section_type=SectionType.HEADING_2,
                    title=stripped,
                    text=stripped,
                    level=2, order=order, language=language,
                ))
                order += 1
                continue

            # â”€â”€ Bullet / list item â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
            if self._BULLET.match(stripped):
                flush_buffer(SectionType.PARAGRAPH, None, 0)
                sections.append(DocumentSection(
                    section_id=f"{doc_id}_s{order:04d}",
                    section_type=SectionType.LIST_ITEM,
                    text=stripped.lstrip("â€¢-*â€“â€”â—‹â–ªâ–  ").strip(),
                    level=0, order=order, language=language,
                ))
                order += 1
                continue

            # â”€â”€ Accumulate into paragraph buffer â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
            buffer.append(stripped)

        # Flush remainder
        flush_buffer(SectionType.PARAGRAPH, None, 0)

        return sections

