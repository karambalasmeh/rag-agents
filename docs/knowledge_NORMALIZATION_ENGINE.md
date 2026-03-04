# Normalization Engine

> **Module 3 — Knowledge Engine Service**
> Takes raw ministry files (PDF, DOCX, TXT) → cleans them → outputs structured, chunk-ready documents.

---

## ▶ How to Run

### Step 1 — Open a terminal in the project root

```bash
cd "X:/Drive/9XAI/Government Tower"
```

---

### Step 2 — Activate the virtual environment

```bash
.venv\Scripts\activate
```

You will see `(.venv)` at the start of your terminal line.

---

### Step 3 — Install dependencies *(first time only)*

```bash
pip install pdfplumber pymupdf python-docx pydantic pydantic-settings fastapi uvicorn
```

---

### Step 4 — Start the server

```bash
cd services/knowledge-service
uvicorn app.main:app --reload
```

You will see:

```
INFO:     Uvicorn running on http://127.0.0.1:8000
INFO:     Application startup complete.
```

---

### Step 5 — Open the UI

Go to **http://127.0.0.1:8000/ui** in your browser.

```
http://127.0.0.1:8000/ui         ← Normalization dashboard  (visual interface)
http://127.0.0.1:8000/docs       ← API explorer  (Swagger)
http://127.0.0.1:8000/health     ← Health check
```

> The server reads the ministry data from `docs/Minsitries Data/` automatically.
> No path configuration needed — the path is resolved from the code itself.

---

## 🖥 Using the Visual Interface

Open **http://127.0.0.1:8000/ui** and you will see a dashboard:

```
┌──────────────────────────────────────────────────────────────────┐
│  Ministry  [ dropdown ▼ ]   [ ▶ Start ]  [ ⏹ Stop ]  [ ✕ Clear ]│
└──────────────────────────────────────────────────────────────────┘
```

**How to use it:**

1. **Choose a ministry** from the dropdown — or select **"All Ministries"** to process everything at once
2. Press **▶ Start** — a progress bar appears immediately
3. Watch the **File Log** update live as each file is processed
   - ✅ green row = success
   - ❌ red row = error
4. Each row shows: filename · type badge (`content` / `use_case`) · language badge (`ar` / `en` / `mixed`) · sections count · character count
5. When finished, summary pills appear: **OK · Failed · Total Sections · Time**
6. Press **⏹ Stop** to cancel at any time, **✕ Clear** to reset the log

---

## 🔌 Using the API

### Normalize one ministry

```
POST http://127.0.0.1:8000/normalize/ministry?ministry_slug=health
```

Replace `health` with any slug from this table:

| Slug | Ministry |
|---|---|
| `health` | Ministry of Health |
| `education` | Ministry of Education |
| `transport` | Ministry of Transport |
| `water` | Ministry of Water |
| `interior` | Ministry of Interior |
| `justice` | Ministry of Justice |
| `agriculture` | Ministry of Agriculture |
| `culture` | Ministry of Culture |
| `digital_economy` | Ministry of Digital Economy |
| `energy` | Ministry of Energy |
| `finance` | Ministry of Finance |
| `labour` | Ministry of Labour |
| `planning` | Ministry of Planning |
| `tourism` | Ministry of Tourism |
| `investment` | Ministry of Investment |
| `higher_education` | Higher Education Ministry |
| `foreign_affairs` | Foreign Affairs Ministry |
| `industry_trade` | Ministry of Industry and Trade |
| `environment` | Ministry of Environment |
| `prime_ministry` | Prime Ministry |
| `youth` | Ministry of Youth |

### Normalize all ministries

```
POST http://127.0.0.1:8000/normalize/all
```

### Health check

```
GET http://127.0.0.1:8000/health
```

---

## 🐍 Using it in Python

### Normalize a single file

```python
import sys
sys.path.insert(0, ".")

from pathlib import Path
from app.services.normalization import NormalizationEngine

engine = NormalizationEngine()

doc = engine.normalize_file(Path("../../docs/Minsitries Data/ministry of health/Health.txt"))

print(doc.ministry)        # "ministry of health"
print(doc.ministry_slug)   # "health"
print(doc.language)        # ARABIC / ENGLISH / MIXED
print(doc.title)           # inferred title
print(len(doc.sections))   # number of detected sections
```

### Normalize one ministry folder

```python
from pathlib import Path
from app.services.normalization import NormalizationEngine

engine = NormalizationEngine()

result = engine.normalize_directory(
    Path("../../docs/Minsitries Data/ministry of health")
)

print(f"Files : {result.successful} OK / {result.failed} failed")
print(f"Time  : {result.duration_seconds}s")

for doc in result.documents:
    print(f"  {doc.document_type.value:8}  {doc.language.value:5}  {doc.title}")
    print(f"           {len(doc.sections)} sections, {doc.clean_char_count:,} chars")
    for link in doc.use_case_links:
        print(f"           → {link.referenced_filename} ({len(link.use_cases)} use-cases)")
```

**Expected output:**

```
Files : 3 OK / 0 failed
Time  : 0.4s

  content   ar     دليل الخدمات 2023
             22 sections, 48,391 chars
  use_case  en     health
             18 sections, 1,537 chars
             → 0003_guide_2023.pdf (7 use-cases)
```

### Normalize all ministries

```python
from pathlib import Path
from app.services.normalization import NormalizationEngine

engine = NormalizationEngine()

results = engine.normalize_all_ministries(
    Path("../../docs/Minsitries Data")
)

for result in results:
    print(f"{result.ministry:50} {result.successful}/{result.total_files} files")
```

---

## What Does It Do?

```
Raw file (PDF / DOCX / TXT)
        ↓
   Load the text
        ↓
   Remove noise  (page numbers, broken characters, junk lines, CID artefacts)
        ↓
   Clean Arabic  (fix letters, remove diacritics, normalize Alef)
        ↓
   Detect structure  (headings, paragraphs, bullet points)
        ↓
   Parse use-case annotations  (from TXT files only)
        ↓
   NormalizedDocument  ✅  (ready for chunking)
```

---

## Understanding the Output

### `NormalizedDocument` — what you get back for each file

| Field | What it is | Example |
|---|---|---|
| `doc_id` | Unique ID (SHA-256 of file path) | `"f28ee143"` |
| `source_path` | Full path to the original file | `"...Health.txt"` |
| `document_type` | `CONTENT` (PDF/DOCX) or `USE_CASE` (TXT) | `DocumentType.CONTENT` |
| `ministry` | Ministry folder name | `"ministry of health"` |
| `ministry_slug` | Clean ID for DB filters | `"health"` |
| `language` | Detected language | `Language.ARABIC` |
| `title` | Document title (from heading or filename) | `"Strategic Plan 2023"` |
| `sections` | List of detected sections | `[DocumentSection, ...]` |
| `full_clean_text` | The entire cleaned text as one string | `"..."` |
| `use_case_links` | Only for TXT files — extracted use-cases | `[UseCaseLink, ...]` |
| `noise_ratio` | How much text was removed during cleaning | `0.13` = 13% noise |
| `normalization_warnings` | Any problems encountered | `["Very short text"]` |

### `DocumentSection` — each piece of structure

```python
for section in doc.sections:
    print(section.section_type)   # h1 / h2 / h3 / paragraph / list_item / doc_ref
    print(section.text)           # the actual text content
    print(section.title)          # heading text (only for headings)
    print(section.order)          # 0, 1, 2, ...
    print(section.language)       # language of this specific section
```

| Type | Meaning |
|---|---|
| `h1` | Main heading |
| `h2` | Sub-heading |
| `h3` | Sub-sub-heading |
| `paragraph` | Regular body text |
| `list_item` | A bullet point |
| `use_case_block` | A use-case description (TXT files only) |
| `doc_ref` | A line referencing a specific PDF |

### `UseCaseLink` — only for TXT annotation files

```python
# Only populated when doc.document_type == "use_case"
for link in doc.use_case_links:
    print(link.referenced_filename)   # "0003_guide_2023.pdf"
    print(link.document_title_hint)   # "Service Directory 2023"
    print(link.use_cases)             # ["Citizen chatbot: ...", ...]
```

---

## Two Types of Documents

| Type | Files | How it is handled |
|---|---|---|
| **CONTENT** | `.pdf` `.docx` | Cleaned and structured into sections — ready for embedding |
| **USE_CASE** | `.txt` | Parsed into `UseCaseLink` objects describing the purpose of each PDF |

---

## What Happens to Arabic Text

| Step | What it does | Example |
|---|---|---|
| Tashkeel removal | Removes diacritics | `كَتَبَ` → `كتب` |
| Alef normalisation | Makes all Alef variants the same | `إأآٱ` → `ا` |
| Teh Marbuta | Normalises for better matching | `مدرسة` → `مدرسه` |
| Tatweel removal | Removes stretch character | `وزاـــرة` → `وزاره` |
| Digit normalisation | Arabic-Indic to Western | `١٢٣` → `123` |
| Font artefact removal | Removes PDF encoding errors | `ʈɢɺ` → removed |

---

## Configuration

Override any setting with a `.env` file in the project root:

```env
# .env  (optional — defaults work out of the box)
MAX_CHARS_PER_DOCUMENT=500000
MIN_CLEAN_CHARS=50
```

| Setting | Default | What it controls |
|---|---|---|
| `MAX_CHARS_PER_DOCUMENT` | `500000` | Safety limit per file |
| `MIN_CLEAN_CHARS` | `50` | Below this, a warning is issued |
| `EMBEDDING_MODEL` | `BAAI/bge-m3` | Placeholder for Module 6 |

> `MINISTRIES_DATA_DIR` is resolved automatically from the code location. No `.env` entry needed.

---

## File Structure

```
services/knowledge-service/
│
├── app/
│   ├── main.py                               ← FastAPI app entry point
│   ├── static/
│   │   └── normalize_ui.html                 ← Visual dashboard
│   ├── api/
│   │   └── normalize_ui.py                   ← SSE stream + UI routes
│   ├── core/
│   │   └── config.py                         ← All settings
│   ├── models/
│   │   └── document.py                       ← Data models
│   └── services/normalization/
│       ├── engine.py                         ← Main entry point
│       ├── loaders/
│       │   ├── pdf_loader.py                 ← PyMuPDF + pdfplumber fallback
│       │   ├── docx_loader.py                ← Word documents
│       │   └── txt_loader.py                 ← Use-case annotation files
│       ├── cleaners/
│       │   ├── arabic_cleaner.py             ← Arabic-specific cleaning
│       │   └── text_cleaner.py               ← General cleaning
│       └── detectors/
│           ├── structure_detector.py         ← Headings, bullets, paragraphs
│           ├── ministry_detector.py          ← Folder name → ministry slug
│           └── usecase_parser.py             ← TXT files → UseCaseLink objects
│
└── app/services/normalization/NORMALIZATION_ENGINE.md  ← This file
```

---

## What Comes Next

| Module | What it does |
|---|---|
| **Module 4 — Versioning Engine** | Hashes `full_clean_text` to detect changes between runs |
| **Module 5 — Chunking Engine** | Splits `sections` into token-aware chunks |
| **Module 6 — Embedding Engine** | Embeds each chunk and stores it in the vector DB |
