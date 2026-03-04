# Knowledge Service — Web Crawler

A general-purpose website crawler built on top of
[crawl4ai](https://github.com/unclecode/crawl4ai) for the **Government Tower** platform.

It deep-crawls any website, auto-tags every page by content type, downloads all PDFs, and
produces structured JSON output ready for ingestion into the knowledge pipeline.

---

## Features

| Capability | Detail |
|---|---|
| **Deep crawl** | BFS traversal up to configurable depth, same-domain only |
| **Content tagging** | Auto-classifies pages: `news` · `laws` · `decisions` · `reports` · `speeches` · `tenders` · `services` · `media` · `about` · `general` |
| **PDF harvesting** | Finds and downloads every PDF linked on the site |
| **Structured output** | One JSON file per page + a `summary.json` index |
| **Interactive CLI** | Prompts for URL, depth, page cap, output folder |
| **Flag mode** | All options passable as CLI arguments for automation |
| **JS-rendered sites** | Uses Playwright (headless Chromium) with scroll & settle |
| **Resume-safe** | Already-downloaded PDFs are skipped on re-runs |

---

## Setup

> Requires Python ≥ 3.10.  The project ships with a dedicated virtual environment.

```bash
# 1. Create virtualenv (Python 3.11)
cd services/knowledge-service/crawl4ai
py -3.11 -m venv .venv

# 2. Install crawl4ai and all dependencies
.venv/Scripts/pip install -e ".[all]"

# 3. Install Playwright browsers + run DB setup
.venv/Scripts/crawl4ai-setup

# 4. Verify
.venv/Scripts/crawl4ai-doctor
```

---

## Usage

### Interactive mode

```bash
.venv/Scripts/python webcrawler.py
```

```
╔══════════════════════════════════════════════════════════════════╗
║              Universal Website Crawler & Tagger                  ║
╚══════════════════════════════════════════════════════════════════╝

  Enter the website URL to crawl: https://moi.gov.jo
  Max crawl depth [3]: 4
  Max pages cap [200]: 300
  Output folder [crawl_output/moi.gov.jo]:
```

### CLI / automation mode

```bash
.venv/Scripts/python webcrawler.py \
  --url      https://moi.gov.jo \
  --depth    4 \
  --max-pages 300 \
  --output   crawl_output/moi
```

| Flag | Default | Description |
|---|---|---|
| `--url` | *(prompted)* | Starting URL |
| `--depth` | `3` | Maximum BFS depth |
| `--max-pages` | `200` | Hard cap on pages crawled |
| `--output` | `crawl_output/<domain>` | Output directory |

---

## Output Structure

```
crawl_output/<domain>/
├── summary.json            ← master index
│     • start_url
│     • total_pages / total_pdfs
│     • tag_breakdown  { news: 45, laws: 12, … }
│     • pages[]        [ { url, tag, title } ]
│     • pdfs[]         [ "https://…/file.pdf" ]
│
├── data/
│   ├── https_example_gov_jo_page1.json
│   ├── https_example_gov_jo_page2.json
│   └── …                  ← one JSON per crawled page
│         • url, tag, title, status_code
│         • markdown (first 5 000 chars)
│         • pdf_links[], link_count, crawled_at
│
└── pdfs/
    ├── document.pdf
    └── …                  ← downloaded PDF files
```

> **Note:** `data/`, `pdfs/`, `downloaded_pdfs/`, and `crawl_output/` are git-ignored.
> Only directory placeholders (`.gitkeep`) are committed.

---

## Content Tags

Tags are assigned by scoring URL patterns and page text against keyword rules.

| Tag | Assigned when the page is about… |
|---|---|
| `news` | Press releases, news articles, announcements |
| `laws` | Legislation, regulations, statutes, ordinances |
| `decisions` | Cabinet or council decisions, decrees |
| `reports` | Annual reports, statistics, assessments |
| `speeches` | Official speeches, statements, addresses |
| `tenders` | Procurement, RFPs, bids, contract awards |
| `services` | E-government services, application forms |
| `media` | Photo galleries, videos, multimedia |
| `about` | Organisation history, mission, org-chart |
| `general` | Everything else |

Tags support both **Arabic** and **English** keywords out of the box.

---

## Scripts

| Script | Purpose |
|---|---|
| [`webcrawler.py`](webcrawler.py) | **Main tool** — interactive universal crawler |
| [`crawl_pm_gov_jo.py`](crawl_pm_gov_jo.py) | pm.gov.jo full-site reference crawl |
| [`test_pm_gov_jo.py`](test_pm_gov_jo.py) | Single-page test + PDF download |

---

## Notes

- The `.venv/` directory is git-ignored. Each developer runs `crawl4ai-setup` once.
- PDF filenames are sanitised from the URL path to avoid filesystem issues.
- External PDF links (e.g. from `moj.gov.jo` referenced on `pm.gov.jo`) are attempted
  but 404s are logged and skipped gracefully.
- Tagging rules live at the top of `webcrawler.py` in the `CONTENT_RULES` list —
  add new tags or keywords there without changing any other code.
