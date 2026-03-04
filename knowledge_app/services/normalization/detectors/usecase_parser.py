"""
Use-Case Parser.

Extracts structured :class:`UseCaseLink` objects from the USE_CASE TXT files.

Each TXT file follows a consistent pattern (with variations):

    1. Document: <filename.pdf> (<optional title>)
    <description text>
    * Use Cases:
        * <use case title>: <description>
        * <use case title>: <description>

    2. Document: ...

The parser is tolerant of variation â€“ it uses a best-effort regex-based
approach and degrades gracefully to whole-block extraction if strict
patterns don't match.
"""

from __future__ import annotations

import re

from knowledge_app.models.document import SectionType, UseCaseLink


class UseCaseParser:

    # Matches the start of a numbered document block.
    # Captures the optional intro number, an optional "Document:" label,
    # and the filename itself.
    _DOC_BLOCK_START = re.compile(
        r"(?:^\s*\d+\.\s*)?(?:Document:|ÙˆØ«ÙŠÙ‚Ø©:|Ù…Ù„Ù:)?\s*"
        r"([\w\u0600-\u06FF\s\-_.()#]+\.(?:pdf|docx|doc))",
        re.IGNORECASE | re.MULTILINE,
    )

    # A line that looks like a parenthetical title hint after the filename
    _TITLE_HINT = re.compile(r"\(([^)]{3,100})\)")

    # Use-case bullets: "* Use Cases:", "Use Cases:", "Ø­Ø§Ù„Ø§Øª Ø§Ù„Ø§Ø³ØªØ®Ø¯Ø§Ù…:"
    _UC_SECTION = re.compile(
        r"(?:use cases?|Ø­Ø§Ù„Ø§Øª\s+Ø§Ù„Ø§Ø³ØªØ®Ø¯Ø§Ù…)[:\s]",
        re.IGNORECASE,
    )

    # Individual bullet lines
    _BULLET = re.compile(r"^\s*[\*\-\u2022\u25aa\u25cf\u25a0]?\s*(.+)$")

    def parse(self, clean_text: str) -> list[UseCaseLink]:
        """
        Parse *clean_text* (from a USE_CASE TXT file) into a list of
        :class:`UseCaseLink` objects.
        """
        links: list[UseCaseLink] = []
        # Split text into blocks wherever a new document reference starts
        positions = [m.start() for m in self._DOC_BLOCK_START.finditer(clean_text)]

        if not positions:
            # No recognisable blocks â€“ return a single fallback link with no filename
            links.append(UseCaseLink(
                referenced_filename="",
                use_cases=self._extract_bullets(clean_text),
                raw_block=clean_text[:2000],
            ))
            return links

        # Add sentinel
        positions.append(len(clean_text))

        for i, start in enumerate(positions[:-1]):
            block = clean_text[start: positions[i + 1]]
            link = self._parse_block(block)
            if link:
                links.append(link)

        return links

    # â”€â”€ Helpers â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    def _parse_block(self, block: str) -> UseCaseLink | None:
        m = self._DOC_BLOCK_START.search(block)
        if not m:
            return None

        filename = m.group(1).strip()

        # Try to find a title hint in parentheses on the same or next line
        title_hint: str | None = None
        # look for parens after the filename on that same line
        line_with_filename = block[m.start(): block.find("\n", m.start()) + 1]
        th = self._TITLE_HINT.search(line_with_filename)
        if th:
            title_hint = th.group(1).strip()

        use_cases = self._extract_bullets(block)

        return UseCaseLink(
            referenced_filename=filename,
            document_title_hint=title_hint,
            use_cases=use_cases,
            raw_block=block[:1500],
        )

    def _extract_bullets(self, text: str) -> list[str]:
        """
        Returns a flat list of bullet-point strings found in *text*.
        Skips the "Use Cases:" heading lines themselves.
        """
        bullets: list[str] = []
        in_uc_section = False

        for line in text.splitlines():
            stripped = line.strip()
            if not stripped:
                continue

            if self._UC_SECTION.search(stripped):
                in_uc_section = True
                continue

            if in_uc_section or re.match(r"^\s*[\*\-\u2022\u25aa\u25cf\u25a0]", line):
                # Remove leading bullet markers and numbers
                clean = re.sub(r"^\s*[\*\-\u2022\u25aa\u25cf\u25a0\d\.]+\s*", "", stripped)
                if clean and len(clean) > 5:
                    bullets.append(clean)

        return bullets

