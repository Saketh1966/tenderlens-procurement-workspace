# TenderLens — SME Tender Intelligence

> **Advisory Decision-Support Only**: TenderLens screens public UK Contracts Finder OCDS notices against an SME capability profile with source-linked citations. It does **not** perform automated tender submissions, scrape gated buyer portals, or infer missing eligibility fields (missing fields remain explicitly `UNKNOWN`).

## Architecture & Pipeline

1. **Canonical OCDS Ingestion & Versioning (`source/tenderlens/ingest.py`, `source/tenderlens/storage.py`)**
   - Fetches bounded official Open Contracting Data Standard (OCDS v1.1) notices from UK Contracts Finder (`Open Government Licence v3.0`) via `scripts/fetch_notices.py`.
   - Canonicalizes by `ocid`, tracks immutable version snapshots in SQLite (`notice_versions`), rejects exact hash duplicates and stale older publication dates (`stale_ignored`), strips `<script>` / event-handler / prompt-injection patterns (`unsafe_content_stripped`), and flags elapsed tender deadlines or awarded notices (`is_stale_deadline`).
2. **BM25 + Dense FAISS + Hybrid RRF Retrieval (`source/tenderlens/retrieval.py`)**
   - Evaluates three retrieval strategies over an identical notice index:
     - `bm25`: `BM25Okapi` lexical scoring
     - `dense`: Local CPU `sentence-transformers/all-MiniLM-L6-v2` embeddings indexed in `FAISS IndexFlatIP`
     - `hybrid`: Weighted Reciprocal Rank Fusion (`rrf_k=60`, `bm25_weight=0.45`, `dense_weight=0.55`)
3. **Cited Eligibility Checklist & Watchlist Workflow (`source/tenderlens/api.py`, `frontend/`)**
   - Evaluates 6 explicit criteria (`SME Suitability`, `CPV Sector Code`, `Contract Value Fit`, `Required Certifications`, `Geographic Region`, `Submission Deadline`) strictly into `MET` / `GAP` / `UNKNOWN` with verbatim OCDS excerpts and clickable source links.
   - Persists bid watchlist status (`shortlisted`, `reviewing`, `disqualified`, `no_bid`) with idempotency keys and exports source-linked comparison tables in CSV or JSON.

## Dataset & Provenance Summary (`reports/data_card.md`)

- **Source**: UK Contracts Finder OCDS Public Notices (`https://www.contractsfinder.service.gov.uk/Published/Notices/OCDS/Search`)
- **License**: Open Government Licence v3.0 (Crown Copyright)
- **Sample Size**: `400` raw OCDS releases -> `350` unique canonical notices (`15` exact duplicates skipped, `35` stale revisions ignored, `258` stale/awarded notices flagged, `34` missing-value notices labeled `UNKNOWN`)

## Held-Out Benchmark Summary (`N=70` held-out test cases, `seed=42`)

Constructed `100` labeled extraction/retrieval cases (`30` dev / `70` untouched held-out) directly from raw OCDS classification & JSON truth before running evaluation (`scripts/build_eval_cases.py`, `scripts/benchmark.py`):

| Mode | Held-Out nDCG@10 | Held-Out Recall@10 | MRR@10 | p50 Latency | p95 Latency |
|---|---:|---:|---:|---:|---:|
| `bm25` | `0.6284` | `0.6674` | `0.8875` | `27.72 ms` | `33.64 ms` |
| `dense` | `0.3905` | `0.4997` | `0.6692` | `25.44 ms` | `30.23 ms` |
| `hybrid` | `0.5275` | `0.6077` | `0.8423` | `38.17 ms` | `62.98 ms` |

- **Field Extraction Macro-F1** (deterministic JSON parser vs independent raw truth on `N=70`): `1.0000` (Stage/CPV/Value/SME exact match = `1.0000`, Certs F1 = `1.0000`)
- **Supported Citation Rate**: `1.0000` (`420/420` criteria linked to OCDS excerpt & URL)
- **Missing Field UNKNOWN Preservation**: `1.0000` (`72/72` omitted OCDS fields remained `UNKNOWN`)
- **False Eligible Rate**: `0.0000` (`0/70`)

> **Honest Ablation Note**: `bm25` outperformed `dense` (`0.6284` vs `0.3905`) because company capability queries include exact 2-digit CPV codes and taxonomy labels matched sharply by lexical term weighting, while MiniLM embeddings trade lexical code specificity for semantic paraphrases. Neither model reads gated PDF attachments behind e-tendering buyer logins.

## Quickstart

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe scripts\fetch_notices.py
.\.venv\Scripts\python.exe scripts\ingest.py
.\.venv\Scripts\python.exe scripts\build_eval_cases.py
.\.venv\Scripts\python.exe scripts\benchmark.py
.\.venv\Scripts\python.exe -m uvicorn source.tenderlens.api:app --host 127.0.0.1 --port 8000
```

## Verification & UI Dashboard

- Lint & unit/integration suite: `ruff check .` and `pytest -v` (see `reports/test_results.txt`)
- Headless Chrome UI & E2E verification: `scripts/smoke_e2e.py` -> `reports/ui_dashboard.png`
- Docker image: `docker build -t tenderlens . && docker run -p 8000:8000 tenderlens`
- CI template: `ci/github-actions-ci.yml`
