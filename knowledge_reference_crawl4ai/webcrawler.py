"""
╔══════════════════════════════════════════════════════════════════╗
║              Universal Website Crawler & Tagger                  ║
║                                                                  ║
║  • Prompts you for a URL to crawl                                ║
║  • Deep-crawls the entire site (same domain, BFS)                ║
║  • Auto-tags every page  (news | laws | decisions | reports |    ║
║    speeches | tenders | services | media | about | general)      ║
║  • Downloads all PDFs found                                      ║
║  • Saves structured JSON per page + a summary                    ║
╚══════════════════════════════════════════════════════════════════╝

Run:
    .venv/Scripts/python webcrawler.py
    .venv/Scripts/python webcrawler.py --url https://example.gov.jo --depth 3
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
import warnings
from datetime import datetime
from pathlib import Path
from typing import Optional
from urllib.parse import urljoin, urlparse

import httpx

warnings.filterwarnings("ignore")

from crawl4ai import (
    AsyncWebCrawler,
    BrowserConfig,
    CrawlerRunConfig,
    CacheMode,
    BFSDeepCrawlStrategy,
    FilterChain,
    DomainFilter,
)

# ─── Content-type tagging rules ──────────────────────────────────────────────
# Each rule has url_keywords (checked against the URL) and text_keywords
# (checked against the page text). URL matches score 3×, text matches 1×.

CONTENT_RULES = [
    {
        "tag": "news",
        "url_keywords":  ["news", "akhbar", "أخبار", "خبر", "newspaper", "press"],
        "text_keywords": ["أخبار", "خبر", "بيان صحفي", "اجتمع", "استقبل",
                          "breaking", "latest news", "press release"],
    },
    {
        "tag": "laws",
        "url_keywords":  ["law", "legislation", "قانون", "تشريع", "نظام",
                          "regulation", "statute", "ordinance"],
        "text_keywords": ["قانون", "تشريع", "مادة", "نصت المادة", "نظام",
                          "التشريعات", "regulation", "article", "clause"],
    },
    {
        "tag": "decisions",
        "url_keywords":  ["decision", "قرار", "decree", "resolution", "ruling"],
        "text_keywords": ["قرار مجلس الوزراء", "قررت", "اتخاذ القرار", "أصدر",
                          "council decided", "cabinet decision", "resolution"],
    },
    {
        "tag": "reports",
        "url_keywords":  ["report", "تقرير", "annual", "سنوي", "statistics",
                          "survey", "assessment"],
        "text_keywords": ["تقرير", "إحصاء", "بيانات", "أداء", "إنجازات",
                          "annual report", "statistics", "findings"],
    },
    {
        "tag": "speeches",
        "url_keywords":  ["speech", "خطاب", "كلمة", "statement", "address",
                          "remarks"],
        "text_keywords": ["خطاب", "كلمة دولته", "كلمة معالي", "ألقى", "تصريح",
                          "speech", "remarks", "statement", "address"],
    },
    {
        "tag": "tenders",
        "url_keywords":  ["tender", "procurement", "مناقصة", "عطاء", "rfp",
                          "bid", "contract"],
        "text_keywords": ["مناقصة", "عطاء", "مشتريات", "المتقدمين",
                          "tender", "procurement", "bid", "rfp", "contract award"],
    },
    {
        "tag": "services",
        "url_keywords":  ["service", "خدمة", "خدمات", "eservice", "portal",
                          "application", "form"],
        "text_keywords": ["خدمة", "خدمات حكومية", "تقديم الطلب", "استمارة",
                          "service", "e-service", "apply", "application form"],
    },
    {
        "tag": "media",
        "url_keywords":  ["media", "photo", "video", "gallery", "صور", "فيديو",
                          "مرئيات", "album", "image"],
        "text_keywords": ["صور", "فيديو", "مقاطع", "ألبوم", "الوسائط",
                          "photo gallery", "video", "album", "images"],
    },
    {
        "tag": "about",
        "url_keywords":  ["about", "من نحن", "عن", "history", "mission",
                          "overview", "profile", "vision"],
        "text_keywords": ["رئاسة مجلس الوزراء", "تأسست", "مهام الوزارة",
                          "الهيكل التنظيمي", "about us", "our mission",
                          "established", "organizational structure"],
    },
]


# ─── Helpers ─────────────────────────────────────────────────────────────────

def classify_page(url: str, text: str) -> str:
    url_lower  = url.lower()
    text_lower = (text or "").lower()
    scores: dict[str, int] = {}
    for rule in CONTENT_RULES:
        tag, score = rule["tag"], 0
        for kw in rule["url_keywords"]:
            if kw.lower() in url_lower:
                score += 3
        for kw in rule["text_keywords"]:
            if kw.lower() in text_lower:
                score += 1
        if score:
            scores[tag] = score
    return max(scores, key=scores.__getitem__) if scores else "general"


def is_pdf_url(url: str) -> bool:
    return urlparse(url.lower().split("?")[0]).path.endswith(".pdf")


def safe_filename(url: str) -> str:
    name = urlparse(url).path.rstrip("/").split("/")[-1]
    name = re.sub(r"[^\w\-.]", "_", name)
    if not name or name == ".pdf":
        name = re.sub(r"[^\w]", "_", urlparse(url).path)[:80] + ".pdf"
    return name or "file.pdf"


def extract_title(html: str) -> str:
    m = re.search(r"<title[^>]*>([^<]+)</title>", html or "", re.IGNORECASE)
    return m.group(1).strip() if m else ""


async def download_pdf(client: httpx.AsyncClient, url: str, dest: Path) -> Optional[str]:
    dest.mkdir(parents=True, exist_ok=True)
    dest_path = dest / safe_filename(url)
    if dest_path.exists():
        print(f"  [SKIP] {dest_path.name}")
        return str(dest_path)
    try:
        r = await client.get(url, follow_redirects=True, timeout=90)
        r.raise_for_status()
        ct = r.headers.get("content-type", "")
        if "pdf" not in ct and not url.lower().endswith(".pdf"):
            return None
        dest_path.write_bytes(r.content)
        print(f"  [PDF]  ✓ {dest_path.name}  ({len(r.content)//1024} KB)")
        return str(dest_path)
    except Exception as e:
        print(f"  [PDF]  ✗ {url[:80]}  → {e}")
        return None


# ─── Interactive prompt ───────────────────────────────────────────────────────

def prompt(question: str, default: str = "") -> str:
    hint = f" [{default}]" if default else ""
    try:
        answer = input(f"{question}{hint}: ").strip()
    except (EOFError, KeyboardInterrupt):
        print()
        sys.exit(0)
    return answer or default


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Universal website crawler: crawls, tags, and downloads PDFs."
    )
    parser.add_argument("--url",       help="Starting URL to crawl")
    parser.add_argument("--depth",     type=int, help="Max crawl depth (default: 3)")
    parser.add_argument("--max-pages", type=int, help="Max pages limit (default: 200)")
    parser.add_argument("--output",    help="Output directory (default: crawl_output/<domain>)")
    return parser.parse_args()


# ─── Main ─────────────────────────────────────────────────────────────────────

BANNER = """
╔══════════════════════════════════════════════════════════════════╗
║              Universal Website Crawler & Tagger                  ║
╚══════════════════════════════════════════════════════════════════╝
"""

async def crawl(start_url: str, max_depth: int, max_pages: int, output_root: Path):
    parsed     = urlparse(start_url)
    domain     = parsed.netloc.lstrip("www.")
    pdf_dir    = output_root / "pdfs"
    data_dir   = output_root / "data"
    pdf_dir.mkdir(parents=True, exist_ok=True)
    data_dir.mkdir(parents=True, exist_ok=True)

    print(f"\n{'='*65}")
    print(f"  Target  : {start_url}")
    print(f"  Domain  : {domain}")
    print(f"  Depth   : {max_depth}    Max pages: {max_pages}")
    print(f"  Output  : {output_root.resolve()}")
    print(f"  Started : {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print(f"{'='*65}\n")

    # ── Strategy ─────────────────────────────────────────────────────────────
    deep_strategy = BFSDeepCrawlStrategy(
        max_depth=max_depth,
        max_pages=max_pages,
        filter_chain=FilterChain(filters=[
            DomainFilter(allowed_domains=[domain, f"www.{domain}"], blocked_domains=[])
        ]),
        include_external=False,
    )

    run_cfg = CrawlerRunConfig(
        cache_mode=CacheMode.BYPASS,
        wait_until="networkidle",
        page_timeout=45_000,
        delay_before_return_html=2.0,
        verbose=False,
        deep_crawl_strategy=deep_strategy,
        js_code="""
            window.scrollTo(0, document.body.scrollHeight / 2);
            await new Promise(r => setTimeout(r, 600));
            window.scrollTo(0, document.body.scrollHeight);
            await new Promise(r => setTimeout(r, 600));
        """,
    )

    # ── Crawl ─────────────────────────────────────────────────────────────────
    print("  Crawling… (this may take a while)\n")
    async with AsyncWebCrawler(config=BrowserConfig(headless=True, verbose=False)) as crawler:
        results = await crawler.arun(url=start_url, config=run_cfg)

    if not isinstance(results, list):
        results = [results]

    print(f"\n  Crawl complete — {len(results)} page(s) retrieved\n")

    # ── Process pages ─────────────────────────────────────────────────────────
    pdf_raw = re.compile(r'https?://[^\s"\'<>]+\.pdf', re.IGNORECASE)
    all_pages:    list[dict] = []
    all_pdf_urls: set[str]  = set()

    for result in results:
        url  = result.url
        text = str(result.markdown) if result.markdown else ""
        tag  = classify_page(url, text)

        page_pdfs: list[str] = []
        for grp in result.links.values():
            for link in grp:
                href = link.get("href", "")
                if href:
                    abs_href = urljoin(url, href)
                    if is_pdf_url(abs_href):
                        page_pdfs.append(abs_href)
                        all_pdf_urls.add(abs_href)
        for raw in pdf_raw.findall(result.html or ""):
            all_pdf_urls.add(raw)
            if raw not in page_pdfs:
                page_pdfs.append(raw)

        record = {
            "url":         url,
            "tag":         tag,
            "title":       extract_title(result.html or ""),
            "status_code": result.status_code,
            "markdown":    text[:5000],
            "pdf_links":   page_pdfs,
            "link_count":  sum(len(v) for v in result.links.values()),
            "crawled_at":  datetime.utcnow().isoformat() + "Z",
        }
        all_pages.append(record)

        slug = re.sub(r"[^\w]", "_", parsed.scheme + "_" + url.replace(f"{parsed.scheme}://", ""))[:80]
        (data_dir / f"{slug}.json").write_text(
            json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8"
        )

        status = "✓" if result.success else "✗"
        print(f"  [{status}] [{tag:<12}]  {url[:70]}")
        if page_pdfs:
            print(f"       └─ {len(page_pdfs)} PDF(s)")

    # ── Download PDFs ─────────────────────────────────────────────────────────
    print(f"\n{'─'*65}")
    print(f"  Downloading {len(all_pdf_urls)} unique PDF(s)…")
    print(f"{'─'*65}")

    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/120.0.0.0 Safari/537.36"
        ),
        "Referer": start_url,
    }
    async with httpx.AsyncClient(headers=headers, verify=False) as http:
        saved = await asyncio.gather(
            *[download_pdf(http, u, pdf_dir) for u in all_pdf_urls],
            return_exceptions=True,
        )
    saved_count = sum(1 for s in saved if isinstance(s, str))

    # ── Tag breakdown ─────────────────────────────────────────────────────────
    tag_counts: dict[str, int] = {}
    for p in all_pages:
        tag_counts[p["tag"]] = tag_counts.get(p["tag"], 0) + 1

    # ── Summary ───────────────────────────────────────────────────────────────
    summary = {
        "crawled_at":    datetime.utcnow().isoformat() + "Z",
        "start_url":     start_url,
        "domain":        domain,
        "total_pages":   len(all_pages),
        "total_pdfs":    saved_count,
        "tag_breakdown": tag_counts,
        "pages": [{"url": p["url"], "tag": p["tag"], "title": p["title"]} for p in all_pages],
        "pdfs":  sorted(all_pdf_urls),
    }
    summary_path = output_root / "summary.json"
    summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")

    # ── Final report ──────────────────────────────────────────────────────────
    print(f"\n{'='*65}")
    print(f"  DONE  —  {domain}")
    print(f"  Pages : {len(all_pages)}    PDFs : {saved_count}/{len(all_pdf_urls)}")
    print(f"\n  Content breakdown:")
    for tag, count in sorted(tag_counts.items(), key=lambda x: -x[1]):
        bar = "█" * min(count, 50)
        print(f"    {tag:<14} {count:>4}  {bar}")
    print(f"\n  Output  → {output_root.resolve()}")
    print(f"  Summary → {summary_path.resolve()}")
    print(f"{'='*65}\n")


def main():
    print(BANNER)
    args = parse_args()

    # ── URL ───────────────────────────────────────────────────────────────────
    url = args.url
    if not url:
        url = prompt("  Enter the website URL to crawl")
        if not url:
            print("  No URL provided. Exiting.")
            sys.exit(1)

    # Normalise — add https:// if missing
    if not url.startswith(("http://", "https://")):
        url = "https://" + url

    # Validate
    parsed = urlparse(url)
    if not parsed.netloc:
        print(f"  Invalid URL: {url}")
        sys.exit(1)

    # ── Depth ─────────────────────────────────────────────────────────────────
    depth = args.depth
    if depth is None:
        raw = prompt("  Max crawl depth", default="3")
        try:
            depth = int(raw)
        except ValueError:
            depth = 3

    # ── Max pages ─────────────────────────────────────────────────────────────
    max_pages = args.max_pages
    if max_pages is None:
        raw = prompt("  Max pages cap", default="200")
        try:
            max_pages = int(raw)
        except ValueError:
            max_pages = 200

    # ── Output dir ────────────────────────────────────────────────────────────
    domain    = parsed.netloc.lstrip("www.")
    default_out = f"crawl_output/{domain}"
    out_str   = args.output or prompt("  Output folder", default=default_out)
    output_root = Path(out_str)

    # ── Run ───────────────────────────────────────────────────────────────────
    asyncio.run(crawl(url, depth, max_pages, output_root))


if __name__ == "__main__":
    main()
