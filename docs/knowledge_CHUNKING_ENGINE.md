# Chunking Engine

> **Module 5 — Knowledge Engine Service**
> Reads pre-normalized JSON files (output of Module 3) → splits each document into
> semantically coherent, token-capped chunks → attaches rich metadata to every chunk
> → outputs `DocumentChunk` objects ready for Module 6 embedding.

> **Input:** `docs/normalized/<ministry>/<stem>.json`  *(run the Normalization Engine first)*
> **Output:** `DocumentChunk` objects with 5-layer metadata, ready for Module 6 embedding

---

## ▶ How to Run

### Step 1 — Open a terminal in the project root

```bash
cd "X:/Drive/9XAI/Government Tower"
```

### Step 2 — Activate the virtual environment

```bash
.venv\Scripts\activate
```

You will see `(.venv)` at the start of your terminal line.

### Step 3 — Install dependencies *(first time only)*

```bash
pip install sentence-transformers tiktoken
```

> `sentence-transformers` downloads `paraphrase-multilingual-MiniLM-L12-v2` (~120 MB) on **first use**, not on install.

### Step 4 — Start the server

```bash
cd services/knowledge-service
python -m uvicorn app.main:app --reload
```

> Always use `python -m uvicorn` — bare `uvicorn` resolves to the Windows Store Python on Windows and will fail.

### Step 5 — Open the UI

```
http://127.0.0.1:8000/chunk/ui   <- Chunking dashboard
http://127.0.0.1:8000/ui         <- Normalization dashboard (run this first)
http://127.0.0.1:8000/docs       <- Swagger API explorer
http://127.0.0.1:8000/health     <- Health check
```

---

## Using the Visual Interface

Open **http://127.0.0.1:8000/chunk/ui**.

```
+------------------------------------------------------------------+
|  Ministry  [ dropdown ]   [ Start ]  [ Stop ]  [ Clear ]        |
|  Chunk Settings  (click to expand)                               |
+------------------------------------------------------------------+
```

**How to use it:**

1. **Choose a ministry** from the dropdown, or **"All Ministries"** to process everything at once.
   > Ministries with no normalized JSON files are greyed out. Run Normalization first.

2. *(Optional)* Expand **Chunk Settings** to tune all 5 parameters:

   | Slider | Default | Phase | What it controls |
   |---|---|---|---|
   | **Max Tokens** | 512 | Phase 2 | Hard cap — no chunk exceeds this size |
   | **Overlap Tokens** | 75 | Phase 3 | Tokens prepended from the previous chunk to preserve context at boundaries |
   | **Min Tokens** | 30 | Phase 2 | Micro-chunks below this are merged into the preceding chunk |
   | **Semantic Threshold** | 0.35 | Phase 1 | Cosine similarity drop that triggers a split (lower = fewer, larger chunks) |
   | **Semantic Window** | 2 | Phase 1 | Smoothing window over the similarity curve — prevents splits on isolated noise sentences |

   All 5 settings are sent to the server on every run and override the config defaults for that request only.

3. *(Optional)* Set a custom **Normalized Data Directory** and **Output Directory** (leave empty to skip saving to disk).

4. Press **Start** — progress bar and live document log appear immediately.

5. When finished, summary pills show: **OK · Failed · Total Chunks · Time**.

6. If an output directory was specified, each document's chunks are saved as:
   `<output_dir>/<ministry_folder>/<stem>_chunks.json`

---

## Using the API

### Chunk one ministry

```
POST http://127.0.0.1:8000/chunk/ministry?ministry_slug=health
```

Reads pre-normalized JSON for the ministry. Returns `MinistryChunkingResult`.

### Chunk all ministries

```
POST http://127.0.0.1:8000/chunk/all
```

Returns `list[MinistryChunkingResult]`.

### Ministry slugs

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

---

## Using it in Python

### Chunk a single document

```python
import json
from pathlib import Path
from app.models.document import NormalizedDocument
from app.services.chunking import ChunkingEngine

chunker = ChunkingEngine()

data   = json.loads(Path("docs/normalized/ministry of health/Health.json").read_text(encoding="utf-8"))
doc    = NormalizedDocument.model_validate(data)
result = chunker.chunk_document(doc)

print(f"Total chunks : {result.total_chunks}")
for chunk in result.chunks:
    label = " > ".join(chunk.heading_breadcrumb) or "(preamble)"
    print(f"  [{chunk.section_label}] {chunk.chunk_id}  {chunk.token_count} tok  {label}")
```

### Chunk an entire ministry folder

```python
import json
from pathlib import Path
from app.models.document import NormalizedDocument, NormalizationResult
from app.services.chunking import ChunkingEngine

chunker  = ChunkingEngine()
norm_dir = Path("docs/normalized/ministry of health")

documents = [
    NormalizedDocument.model_validate(json.loads(f.read_text(encoding="utf-8")))
    for f in sorted(norm_dir.glob("*.json"))
]
norm_result = NormalizationResult(
    ministry="ministry of health",
    total_files=len(documents), successful=len(documents), failed=0,
    documents=documents,
)

result = chunker.chunk_directory(norm_result)
print(f"{result.total_chunks} chunks from {result.total_documents} documents  ({result.duration_seconds}s)")
```

### Override all 5 settings at runtime

```python
chunker = ChunkingEngine(
    max_tokens=256,
    overlap_tokens=50,
    min_tokens=20,
    semantic_threshold=0.4,   # higher = splits more aggressively
    semantic_window=3,        # smoother similarity curve
)
```

---

## How the Pipeline Works

```
docs/normalized/<ministry>/<stem>.json
        |
        v
  Deserialize NormalizedDocument  (M3 output)
        |
        v
  Route by document type
  +------------------------+---------------------------+
  |  CONTENT (PDF / DOCX)  |  USE_CASE (TXT)           |
  |                        |                           |
  |  Walk sections in      |  One chunk per            |
  |  order, maintaining    |  UseCaseLink:             |
  |  h1/h2/h3 breadcrumb   |  referenced filename      |
  |  stack                 |  + use-case bullets       |
  |                        |  embedded together        |
  |  -- Phase 1 --         |                           |
  |  Semantic boundary     |                           |
  |  detection (MiniLM)    |                           |
  |                        |                           |
  |  -- Phase 2 --         |                           |
  |  Recursive token-cap   |                           |
  |  enforcement           |                           |
  |                        |                           |
  |  -- Phase 3 --         |                           |
  |  Overlap stitching     |                           |
  +----------+-------------+-----------+---------------+
             |                         |
             v                         v
         _finalise()
           chunk_id, chunk_number, section_label,
           position_ratio, overlap_tokens_next
             |
             v
         DocumentChunk list  [ready for M6 embedding]
```

---

## Phase 1 — Semantic Boundary Detection

The engine uses **`paraphrase-multilingual-MiniLM-L12-v2`** (120 MB, Arabic + English) to find where topic shifts occur within a section. This is a *boundary detector* — not the production embedding model.

```
Sentences in section
        |
        v
  Batch embed with MiniLM  (lazy-loaded, thread-safe singleton)
        |
        v
  Cosine similarity between consecutive sentence pairs
  e.g.  [0.91, 0.87, 0.82, 0.21, 0.85, 0.88]
                                   ^
                            similarity drop -> split candidate
        |
        v
  Sliding-window smoothing  (window=2 by default)
  -- prevents splitting on a single noisy or transitional sentence
        |
        v
  Split where smoothed similarity < threshold (0.35 default)
        |
        v
  Sentence groups -> proceed to Phase 2
```

If the model is unavailable (first-use download, or offline), the engine **falls back silently** to token-based sentence grouping.

---

## Phase 2 — Recursive Token-Cap Enforcement

Each sentence group from Phase 1 is packed into chunks that respect the hard token limit:

```
For each sentence group:
  if fits in max_tokens:
    keep as-is
    if < min_tokens AND previous chunk exists: merge into previous
  else:
    split_by_tokens() recursively until all pieces <= max_tokens
    apply same micro-chunk merging to each piece
```

This guarantees **no chunk ever exceeds `max_tokens`** regardless of how long any semantic group is.

---

## Phase 3 — Overlap Stitching

To preserve context at boundaries, the **last `overlap_tokens` tokens** of each chunk are prepended to the start of the next chunk. The overlap is embedded in the text itself — this means:

- `overlap_tokens_prev` on a chunk = how many tokens at its start were copied from the previous chunk
- `overlap_tokens_next` on a chunk = how many tokens were borrowed by the next chunk

---

## Section Labels — Hierarchical Numbering

Every chunk gets a `section_label` encoding its position in the document hierarchy:

```
section_label = "{h1_section_index}.{chunk_within_section}"
```

| label | Meaning |
|---|---|
| `"0.1"`, `"0.2"` | Preamble — before the first heading |
| `"1.1"`, `"1.2"`, `"1.3"` | Chunks inside the 1st H1 section |
| `"2.1"`, `"2.2"` | Chunks inside the 2nd H1 section |
| `"5.3"` | 3rd chunk inside the 5th H1 section |

The label resets whenever the first entry of `heading_breadcrumb` changes. This lets the retrieval engine reconstruct document structure from metadata alone.

---

## Retrieval Neighbour Lookup

Every chunk ID encodes its document and sequential position:

```
3ff03e8ddc4a9259_c0005
|                 |
|                 +-- 4-digit 1-based sequence number
+-- doc_id  (SHA-256[:16] of the relative source path)
```

Fetch immediate neighbours at retrieval time **without a second vector search**:

```python
prev_id = f"{doc_id}_c{chunk_number - 1:04d}"
next_id = f"{doc_id}_c{chunk_number + 1:04d}"
```

---

## Understanding the Output

### DocumentChunk -- the metadata layers

#### Layer 1 -- Identity

| Field | What it is | Example |
|---|---|---|
| `chunk_id` | Globally unique ID | `"3ff03e8d_c0005"` |
| `chunk_number` | 1-based position in document | `5` |
| `total_chunks` | Total chunks in this document | `91` |
| `chunk_index` | 0-based index | `4` |
| `is_first` | True on the first chunk | `false` |
| `is_last` | True on the last chunk | `false` |
| `section_label` | Hierarchical position `"{h1}.{n}"` | `"3.2"` |

#### Layer 2 -- Breadcrumb

| Field | What it is | Example |
|---|---|---|
| `heading_breadcrumb` | h1 -> h2 -> h3 titles at the point of this chunk | `["الماده 5", "الفقرة أ"]` |
| `primary_section_type` | Type of the source section | `"paragraph"` |
| `section_ids` | IDs of M3 DocumentSection(s) this chunk was built from | `["3ff03e8d_s0012"]` |

#### Layer 3 -- Provenance

| Field | What it is | Example |
|---|---|---|
| `doc_id` | Parent document ID | `"3ff03e8d"` |
| `document_title` | Title extracted by M3 | `"نظام السلك الدبلوماسي"` |
| `source_path` | Portable relative path: `ministry/filename` | `"foreign affairs ministry/0026_...pdf"` |
| `document_type` | CONTENT or USE_CASE | `"content"` |
| `ministry` | Ministry folder name | `"foreign affairs ministry"` |
| `ministry_slug` | Canonical DB filter key | `"foreign_affairs"` |
| `language` | Detected language | `"ar"` |

> **`source_path` is deployment-portable** -- stores `ministry_folder/filename.pdf`, not the local absolute path. Safe to store in Qdrant and ship to any environment.

#### Layer 4 -- Quality signals

| Field | What it is | Example |
|---|---|---|
| `token_count` | Tokens in this chunk | `312` |
| `char_count` | Characters in this chunk | `1028` |
| `position_ratio` | Doc position: 0.0 = start, 1.0 = end | `0.42` |
| `overlap_tokens_prev` | Tokens prepended from the previous chunk | `75` |
| `overlap_tokens_next` | Tokens borrowed by the next chunk | `75` |
| `semantic_score` | Cosine similarity drop that triggered the split before this chunk | `0.21` |
| `chunked_at` | UTC timestamp | `2026-03-02T08:23:16Z` |

---

### ChunkingResult -- one per document

```python
result.doc_id            # parent document ID
result.document_title    # title from M3
result.total_chunks      # number of chunks produced
result.chunks            # list[DocumentChunk]
result.warnings          # any problems encountered
result.duration_seconds  # processing time
```

### MinistryChunkingResult -- one per ministry folder

```python
result.ministry          # folder name
result.total_documents   # docs processed
result.total_chunks      # total chunks across all docs
result.successful        # docs without error
result.failed            # docs that raised an exception
result.results           # list[ChunkingResult]
result.errors            # [{"doc_id": ..., "error": ...}, ...]
result.duration_seconds  # total time
```

---

## Two Document Types

| Type | Source files | How it is chunked |
|---|---|---|
| **CONTENT** | `.pdf`, `.docx` | Sections walked in order; h1/h2/h3 breadcrumb tracked; hybrid semantic + recursive split; overlap stitched |
| **USE_CASE** | `.txt` | One chunk per UseCaseLink -- referenced filename + use-case bullets embedded together as a single unit |

---

## Configuration

Override any setting in a `.env` file at the project root:

```env
# .env  (optional -- all defaults work out of the box)
NORMALIZED_DATA_DIR=docs/normalized
CHUNK_MAX_TOKENS=512
CHUNK_OVERLAP_TOKENS=75
CHUNK_MIN_TOKENS=30
CHUNK_SEMANTIC_THRESHOLD=0.35
CHUNK_SEMANTIC_WINDOW=2
SEMANTIC_MODEL=sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2
```

| Setting | Default | Phase | What it controls |
|---|---|---|---|
| `NORMALIZED_DATA_DIR` | `docs/normalized` | -- | Root folder of pre-normalized JSON files |
| `CHUNK_MAX_TOKENS` | `512` | Phase 2 | Hard token cap -- no chunk may exceed this |
| `CHUNK_OVERLAP_TOKENS` | `75` | Phase 3 | Tokens prepended from the previous chunk |
| `CHUNK_MIN_TOKENS` | `30` | Phase 2 | Micro-chunks below this are merged into the previous chunk |
| `CHUNK_SEMANTIC_THRESHOLD` | `0.35` | Phase 1 | Cosine similarity below this triggers a boundary split |
| `CHUNK_SEMANTIC_WINDOW` | `2` | Phase 1 | Sliding-window size for smoothing similarity scores |
| `SEMANTIC_MODEL` | `paraphrase-multilingual-MiniLM-L12-v2` | Phase 1 | Boundary detection model only -- NOT the production embedding model |

---

## File Structure

```
services/knowledge-service/
|
+-- app/
    +-- main.py                            <- POST /chunk/ministry  /chunk/all
    +-- static/
    |   +-- normalize_ui.html             <- Normalization dashboard (M3)
    |   +-- chunk_ui.html                 <- Chunking dashboard (M5)
    +-- api/
    |   +-- normalize_ui.py               <- SSE stream for normalization
    |   +-- chunk_ui.py                   <- GET /chunk/ui/stream  (SSE)
    +-- core/
    |   +-- config.py                     <- All chunking + path settings
    +-- models/
    |   +-- document.py                   <- DocumentChunk, ChunkingResult, MinistryChunkingResult
    +-- services/
        +-- normalization/
        |   +-- detectors/
        |       +-- structure_detector.py <- Arabic heading detection (handles OCR variants)
        +-- chunking/
            +-- __init__.py               <- Exports ChunkingEngine
            +-- engine.py                 <- Orchestrator: routes, walks, finalises
            +-- CHUNKING_ENGINE.md        <- This file
            +-- splitters/
                +-- __init__.py           <- Exports BaseSplitter, SemanticSplitter
                +-- base.py               <- tiktoken tokenizer + sentence segmentation
                +-- semantic_splitter.py  <- Phase 1 (MiniLM) + Phase 2 (recursive) + Phase 3 (overlap)
```

---

## What Comes Next

| Module | What it does |
|---|---|
| **Module 6 -- Embedding Engine** | Encodes each `DocumentChunk.text` with `BAAI/bge-m3` and upserts into Qdrant at `localhost:6333`, collection `knowledge_chunks`. Uses `chunk_id` as the Qdrant point ID and `source_path`, `ministry_slug`, `section_label`, `language` as filterable payload fields. |
