"""
Ministry Detector.

Derives a clean, consistent ministry identifier from a file path by reading
the parent folder name. Also provides a mapping from raw folder names to
canonical slugs used as metadata filters in the vector DB.
"""

from __future__ import annotations

import re
from pathlib import Path


# ---------------------------------------------------------------------------
# Canonical slug map
# Covers every folder that currently exists under docs/Minsitries Data/
# ---------------------------------------------------------------------------
_FOLDER_TO_SLUG: dict[str, str] = {
    "foreign affairs ministry": "foreign_affairs",
    "higher education ministry": "higher_education",
    "ministry 18": "ministry_18",
    "ministry 19": "ministry_19",
    "ministry 20": "ministry_20",
    "ministry environment": "environment",
    "ministry industry-trade": "industry_trade",
    "ministry interior": "interior",
    "ministry justice": "justice",
    "ministry of agriculture": "agriculture",
    "ministry of culture": "culture",
    "ministry of digital economy": "digital_economy",
    "ministry of education": "education",
    "ministry of energy": "energy",
    "ministry of finance": "finance",
    "ministry of health": "health",
    "ministry of investment + general document for all ministries": "investment",
    "ministry of labour": "labour",
    "ministry of planning": "planning",
    "ministry of tourism": "tourism",
    "ministry of water": "water",
    "ministry of youth": "youth",
    "ministry prime-ministry": "prime_ministry",
    "ministry transport": "transport",
}


def _slugify(text: str) -> str:
    """Fallback: turn any string into a safe snake_case slug."""
    text = text.lower().strip()
    text = re.sub(r"[^a-z0-9\s_]", "", text)
    text = re.sub(r"\s+", "_", text)
    return text.strip("_")


class MinistryDetector:
    """Resolves the ministry name and slug from a file's parent folder."""

    def detect(self, file_path: Path) -> tuple[str, str]:
        """
        Returns (ministry_name, ministry_slug).

        The ministry is identified as the direct child of the
        ``docs/Minsitries Data/`` root, regardless of how deep the file sits.
        """
        parts = file_path.parts

        # Walk up from the file looking for the ministry folder
        # (the folder whose parent is the "Minsitries Data" root)
        for i in range(len(parts) - 1, 0, -1):
            parent_name = parts[i - 1].lower()
            if "minsitries data" in parent_name or "ministries data" in parent_name:
                folder_name = parts[i].lower()
                slug = _FOLDER_TO_SLUG.get(folder_name, _slugify(folder_name))
                return parts[i], slug  # original casing, slug

        # Fallback: use immediate parent folder
        folder = file_path.parent.name
        slug = _FOLDER_TO_SLUG.get(folder.lower(), _slugify(folder))
        return folder, slug
