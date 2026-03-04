"""
Full-site crawler for https://pm.gov.jo
─────────────────────────────────────────────────────────────────────────────
• Deep-crawls every page under pm.gov.jo (BFS, same-domain only)
• Tags each page by content type  (news | laws | decisions | reports |
  speeches | tenders | services | media | about | general)
• Saves structured JSON  →  output/data/
• Downloads every PDF   →  output/pdfs/
• Writes a summary      →  output/summary.json
─────────────────────────────────────────────────────────────────────────────
Run:
    .venv/Scripts/python crawl_pm_gov_jo.py
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
import re
import warnings
from datetime import datetime
from pathlib import Path
from typing import Optional
from urllib.parse import urljoin, urlparse

import httpx

warnings.filterwarnings("ignore")   # suppress urllib3/chardet version noise

from crawl4ai import (
    AsyncWebCrawler,
    BrowserConfig,
    CrawlerRunConfig,
    CacheMode,
    BFSDeepCrawlStrategy,
    FilterChain,
    DomainFilter,
)

# ─── Configuration ───────────────────────────────────────────────────────────

START_URL        = "https://pm.gov.jo/Default/Ar"
BASE_DOMAIN      = "pm.gov.jo"
OUTPUT_ROOT      = Path("output")
PDF_DIR          = OUTPUT_ROOT / "pdfs"
DATA_DIR         = OUTPUT_ROOT / "data"

MAX_DEPTH        = 4      # how many link-hops from the start page
MAX_PAGES        = 300    # safety cap
CONCURRENCY      = 5      # parallel browser pages
PAGE_TIMEOUT_MS  = 45_000

# ─── Content-type tagging rules ───────────────────────────────────────────────
#
# Each rule is a dict with:
#   url_keywords   – substrings checked against the page URL  (case-insensitive)
#   text_keywords  – Arabic/English words checked against the page text
#   tag            – the label to assign

CONTENT_RULES = [
    {
        "tag": "news",
        "url_keywords":  ["news", "akhbar", "أخبار", "خبر"],
        "text_keywords": ["أخبار", "خبر", "بيان صحفي", "اجتمع", "استقبل", "أكد رئيس"],
    },
    {
        "tag": "laws",
        "url_keywords":  ["law", "legislation", "قانون", "تشريع", "نظام"],
        "text_keywords": ["قانون", "تشريع", "مادة", "نصت المادة", "نظام", "التشريعات"],
    },
    {
        "tag": "decisions",
        "url_keywords":  ["decision", "قرار", "decree"],
        "text_keywords": ["قرار مجلس الوزراء", "قررت", "اتخاذ القرار", "أصدر"],
    },
    {
        "tag": "reports",
        "url_keywords":  ["report", "تقرير", "annual", "سنوي"],
        "text_keywords": ["تقرير", "إحصاء", "بيانات", "أداء", "إنجازات"],
    },
    {
        "tag": "speeches",
        "url_keywords":  ["speech", "خطاب", "كلمة"],
        "text_keywords": ["خطاب", "كلمة دولته", "كلمة معالي", "ألقى", "تصريح"],
    },
    {
        "tag": "tenders",
        "url_keywords":  ["tender", "procurement", "مناقصة", "عطاء"],
        "text_keywords": ["مناقصة", "عطاء", "مشتريات", "المتقدمين", "المشاركة في العطاء"],
    },
    {
        "tag": "services",
        "url_keywords":  ["service", "خدمة", "خدمات", "eservice"],
        "text_keywords": ["خدمة", "خدمات حكومية", "تقديم الطلب", "استمارة", "خدمة إلكترونية"],
    },
    {
        "tag": "media",
        "url_keywords":  ["media", "photo", "video", "gallery", "صور", "فيديو", "مرئيات"],
        "text_keywords": ["صور", "فيديو", "مقاطع", "ألبوم", "الوسائط"],
    },
    {
        "tag": "about",
        "url_keywords":  ["about", "من نحن", "عن", "history", "mission"],
        "text_keywords": ["رئاسة مجلس الوزراء", "تأسست", "مهام الوزارة", "الهيكل التنظيمي"],
    },
]


def classify_page(url: str, text: str) -> str:
    """Return the best-matching content-type tag for this page."""
    url_lower  = url.lower()
    text_lower = (text or "").lower()

    scores: dict[str, int] = {}
    for rule in CONTENT_RULES:
        tag   = rule["tag"]
        score = 0
        for kw in rule["url_keywords"]:
            if kw.lower() in url_lower:
                score += 3          # URL match is strong signal
        for kw in rule["text_keywords"]:
            if kw.lower() in text_lower:
                score += 1
        if score:
            scores[tag] = score

    if not scores:
        return "general"
    return max(scores, key=scores.__getitem__)


# ─── PDF helpers ──────────────────────────────────────────────────────────────

def is_pdf_url(url: str) -> bool:
    path = urlparse(url.lower().split("?")[0]).path
    return path.endswith(".pdf")


def safe_filename(url: str) -> str:
    name = urlparse(url).path.rstrip("/").split("/")[-1]
    name = re.sub(r"[^\w\-.]", "_", name)
    if not name or name == ".pdf":
        name = re.sub(r"[^\w]", "_", urlparse(url).path)[:80] + ".pdf"
    return name or "file.pdf"


async def download_pdf(client: httpx.AsyncClient, url: str, dest: Path) -> Optional[str]:
    dest.parent.mkdir(parents=True, exist_ok=True)
    filename  = safe_filename(url)
    dest_path = dest / filename

    if dest_path.exists():
        print(f"  [SKIP PDF] {filename}")
        return str(dest_path)

    try:
        r = await client.get(url, follow_redirects=True, timeout=90)
        r.raise_for_status()
        ct = r.headers.get("content-type", "")
        if "pdf" not in ct and not url.lower().endswith(".pdf"):
            print(f"  [SKIP PDF] not a PDF content-type: {url}")
            return None
        dest_path.write_bytes(r.content)
        print(f"  [PDF] ✓ {filename}  ({len(r.content)//1024} KB)")
        return str(dest_path)
    except Exception as e:
        print(f"  [PDF] ✗ {url}  → {e}")
        return None


# ─── Main ─────────────────────────────────────────────────────────────────────

async def main():
    PDF_DIR.mkdir(parents=True, exist_ok=True)
    DATA_DIR.mkdir(parents=True, exist_ok=True)

    # ── Browser & crawl settings ──────────────────────────────────────────────
    browser_cfg = BrowserConfig(headless=True, verbose=False)

    # ── Deep-crawl strategy: BFS, same domain only ────────────────────────────
    domain_filter = DomainFilter(
        allowed_domains=[BASE_DOMAIN],
        blocked_domains=[],
    )
    filter_chain = FilterChain(filters=[domain_filter])

    deep_strategy = BFSDeepCrawlStrategy(
        max_depth=MAX_DEPTH,
        max_pages=MAX_PAGES,
        filter_chain=filter_chain,
        include_external=False,
    )

    run_cfg = CrawlerRunConfig(
        cache_mode=CacheMode.BYPASS,
        wait_until="networkidle",
        page_timeout=PAGE_TIMEOUT_MS,
        delay_before_return_html=2.0,
        verbose=False,
        deep_crawl_strategy=deep_strategy,   # ← must live inside CrawlerRunConfig
        js_code="""
            window.scrollTo(0, document.body.scrollHeight / 2);
            await new Promise(r => setTimeout(r, 800));
            window.scrollTo(0, document.body.scrollHeight);
            await new Promise(r => setTimeout(r, 800));
        """,
    )

    # ── Crawl ─────────────────────────────────────────────────────────────────
    print(f"\n{'='*65}")
    print(f"  pm.gov.jo – Full Site Crawler")
    print(f"  Start : {START_URL}")
    print(f"  Depth : {MAX_DEPTH}    Max pages: {MAX_PAGES}")
    print(f"  Time  : {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print(f"{'='*65}\n")

    all_pages:   list[dict] = []
    all_pdf_urls: set[str]  = set()
    pdf_raw_pattern = re.compile(r'https?://[^\s"\'<>]+\.pdf', re.IGNORECASE)

    async with AsyncWebCrawler(config=browser_cfg) as crawler:
        # With deep_crawl_strategy set, arun() returns List[CrawlResult]
        results = await crawler.arun(url=START_URL, config=run_cfg)

    if not isinstance(results, list):
        results = [results]   # fallback: single-page mode

    print(f"\n[CRAWL] Finished – {len(results)} page(s) retrieved\n")

    # ── Process each result ───────────────────────────────────────────────────
    for result in results:
        url  = result.url
        text = str(result.markdown) if result.markdown else ""
        tag  = classify_page(url, text)

        # Collect PDF links from this page
        page_pdfs: list[str] = []
        for group in result.links.values():
            for link in group:
                href = link.get("href", "")
                if href:
                    abs_href = urljoin(url, href)
                    if is_pdf_url(abs_href):
                        page_pdfs.append(abs_href)
                        all_pdf_urls.add(abs_href)

        # Also scan raw HTML for PDF hrefs the link extractor may miss
        for raw_pdf in pdf_raw_pattern.findall(result.html or ""):
            all_pdf_urls.add(raw_pdf)
            if raw_pdf not in page_pdfs:
                page_pdfs.append(raw_pdf)

        # Build page record
        page_record = {
            "url":          url,
            "tag":          tag,
            "status_code":  result.status_code,
            "title":        _extract_title(result.html or ""),
            "markdown":     text[:5000],       # first 5 000 chars
            "pdf_links":    page_pdfs,
            "link_count":   sum(len(v) for v in result.links.values()),
            "crawled_at":   datetime.utcnow().isoformat() + "Z",
        }
        all_pages.append(page_record)

        # Save individual page JSON
        safe_slug = re.sub(r"[^\w]", "_", urlparse(url).path.strip("/"))[:80] or "root"
        json_path = DATA_DIR / f"{safe_slug}.json"
        json_path.write_text(
            json.dumps(page_record, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

        status_icon = "✓" if result.success else "✗"
        print(f"  [{status_icon}] [{tag:<12}]  {url[:75]}")
        if page_pdfs:
            print(f"         └─ {len(page_pdfs)} PDF link(s) found")

    # ── Download all PDFs ─────────────────────────────────────────────────────
    print(f"\n{'─'*65}")
    print(f"  Downloading {len(all_pdf_urls)} unique PDF(s)…")
    print(f"{'─'*65}")

    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/120.0.0.0 Safari/537.36"
        ),
        "Referer": START_URL,
    }
    pdf_results: dict[str, Optional[str]] = {}
    async with httpx.AsyncClient(headers=headers, verify=False) as http:
        tasks = {url: download_pdf(http, url, PDF_DIR) for url in all_pdf_urls}
        done  = await asyncio.gather(*tasks.values(), return_exceptions=True)
        for url, outcome in zip(tasks.keys(), done):
            pdf_results[url] = outcome if isinstance(outcome, str) else None

    saved_pdfs = [p for p in pdf_results.values() if p]

    # ── Tag summary ───────────────────────────────────────────────────────────
    tag_counts: dict[str, int] = {}
    for p in all_pages:
        tag_counts[p["tag"]] = tag_counts.get(p["tag"], 0) + 1

    # ── Write summary ─────────────────────────────────────────────────────────
    summary = {
        "crawled_at":   datetime.utcnow().isoformat() + "Z",
        "start_url":    START_URL,
        "total_pages":  len(all_pages),
        "total_pdfs":   len(saved_pdfs),
        "tag_breakdown": tag_counts,
        "pages": [
            {"url": p["url"], "tag": p["tag"], "title": p["title"]}
            for p in all_pages
        ],
        "pdfs": sorted(all_pdf_urls),
    }
    summary_path = OUTPUT_ROOT / "summary.json"
    summary_path.write_text(
        json.dumps(summary, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    # ── Final report ──────────────────────────────────────────────────────────
    print(f"\n{'='*65}")
    print(f"  DONE")
    print(f"  Pages crawled : {len(all_pages)}")
    print(f"  PDFs saved    : {len(saved_pdfs)}/{len(all_pdf_urls)}")
    print(f"\n  Content breakdown:")
    for tag, count in sorted(tag_counts.items(), key=lambda x: -x[1]):
        bar = "█" * count
        print(f"    {tag:<14} {count:>4}  {bar}")
    print(f"\n  Output → {OUTPUT_ROOT.resolve()}")
    print(f"  Summary → {summary_path.resolve()}")
    print(f"{'='*65}\n")


def _extract_title(html: str) -> str:
    """Extract <title> text from raw HTML."""
    m = re.search(r"<title[^>]*>([^<]+)</title>", html, re.IGNORECASE)
    return m.group(1).strip() if m else ""


if __name__ == "__main__":
    asyncio.run(main())
