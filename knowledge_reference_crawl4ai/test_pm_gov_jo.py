"""
Test script: Crawl https://pm.gov.jo/Default/Ar and download any PDFs found.
"""

import asyncio
import os
import re
import httpx
from urllib.parse import urljoin, urlparse
from crawl4ai import AsyncWebCrawler, BrowserConfig, CrawlerRunConfig, CacheMode


TARGET_URL = "https://pm.gov.jo/Default/Ar"
OUTPUT_DIR = "downloaded_pdfs"


def is_pdf_url(url: str) -> bool:
    """Return True if the URL points to a PDF file."""
    parsed = urlparse(url.lower().split("?")[0])
    return parsed.path.endswith(".pdf")


def safe_filename(url: str) -> str:
    """Derive a safe file name from a URL."""
    name = urlparse(url).path.rstrip("/").split("/")[-1]
    name = re.sub(r"[^\w\-.]", "_", name)
    if not name or name == ".pdf":
        name = re.sub(r"[^\w]", "_", urlparse(url).path)[:80] + ".pdf"
    return name


async def download_pdf(client: httpx.AsyncClient, url: str, dest_dir: str) -> str | None:
    """Download a single PDF and save it; return the local path or None on failure."""
    filename = safe_filename(url)
    dest_path = os.path.join(dest_dir, filename)

    if os.path.exists(dest_path):
        print(f"  [SKIP] Already exists: {filename}")
        return dest_path

    try:
        response = await client.get(url, follow_redirects=True, timeout=60)
        response.raise_for_status()

        # Double-check it really is a PDF
        content_type = response.headers.get("content-type", "")
        if "pdf" not in content_type and not url.lower().endswith(".pdf"):
            print(f"  [WARN] Skipping (not PDF content-type): {url}")
            return None

        with open(dest_path, "wb") as f:
            f.write(response.content)
        print(f"  [OK]   Saved {len(response.content) // 1024} KB → {filename}")
        return dest_path

    except Exception as e:
        print(f"  [FAIL] {url}\n         {e}")
        return None


async def main():
    os.makedirs(OUTPUT_DIR, exist_ok=True)

    browser_cfg = BrowserConfig(
        headless=True,
        verbose=False,
    )

    run_cfg = CrawlerRunConfig(
        cache_mode=CacheMode.BYPASS,          # always fetch fresh
        wait_until="networkidle",             # wait for dynamic content
        page_timeout=60000,
        delay_before_return_html=3.0,         # extra settle time for JS
        screenshot=True,                      # capture what the browser sees
        verbose=True,
        # scroll slowly to trigger lazy-loading
        js_code="""
            window.scrollTo(0, document.body.scrollHeight / 2);
            await new Promise(r => setTimeout(r, 1500));
            window.scrollTo(0, document.body.scrollHeight);
            await new Promise(r => setTimeout(r, 1500));
        """,
    )

    print(f"\n{'='*60}")
    print(f"Crawling: {TARGET_URL}")
    print(f"{'='*60}\n")

    async with AsyncWebCrawler(config=browser_cfg) as crawler:
        result = await crawler.arun(url=TARGET_URL, config=run_cfg)

    if not result.success:
        print(f"[ERROR] Crawl failed: {result.error_message}")
        return

    print(f"[OK] Page crawled — status {result.status_code}")

    # Save screenshot so we can see what the browser actually rendered
    if result.screenshot:
        import base64
        ss_path = os.path.join(OUTPUT_DIR, "screenshot.png")
        with open(ss_path, "wb") as f:
            f.write(base64.b64decode(result.screenshot))
        print(f"[SS]  Screenshot saved → {ss_path}")

    # Show a snippet of the markdown / HTML for debugging
    if result.markdown:
        snippet = str(result.markdown).strip()[:200]
        print(f"\n[MARKDOWN preview]\n{snippet}\n")
    else:
        html_snippet = (result.html or "")[:300]
        print(f"\n[HTML preview]\n{html_snippet}\n")

    # ── Collect all links (internal + external) ──────────────────────────────
    all_links: list[str] = []
    for group in result.links.values():          # "internal" / "external"
        for link in group:
            href = link.get("href", "")
            if href:
                # Make absolute
                absolute = urljoin(TARGET_URL, href)
                all_links.append(absolute)

    # Also scan raw HTML for PDF references missed by the link extractor
    raw_pdf_pattern = re.compile(r'https?://[^\s"\'<>]+\.pdf', re.IGNORECASE)
    html_pdfs = raw_pdf_pattern.findall(result.html or "")
    all_links.extend(html_pdfs)

    pdf_urls = sorted(set(url for url in all_links if is_pdf_url(url)))

    print(f"\n[LINKS] Total links found : {len(all_links)}")
    print(f"[LINKS] PDF links found   : {len(pdf_urls)}")

    if not pdf_urls:
        print("\nNo PDFs found on the page.")
        return

    print(f"\n{'─'*60}")
    print(f"Downloading {len(pdf_urls)} PDF(s) → ./{OUTPUT_DIR}/")
    print(f"{'─'*60}")

    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/120.0.0.0 Safari/537.36"
        ),
        "Referer": TARGET_URL,
    }

    async with httpx.AsyncClient(headers=headers, verify=False) as client:
        tasks = [download_pdf(client, url, OUTPUT_DIR) for url in pdf_urls]
        saved = await asyncio.gather(*tasks)

    successful = [p for p in saved if p]
    print(f"\n{'='*60}")
    print(f"Done. {len(successful)}/{len(pdf_urls)} PDF(s) saved to ./{OUTPUT_DIR}/")
    print(f"{'='*60}\n")


if __name__ == "__main__":
    asyncio.run(main())
