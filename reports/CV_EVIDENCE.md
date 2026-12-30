# CV Evidence — Project 05: TenderLens (SME Tender Intelligence)

- **Repository**: `https://github.com/Saketh1966/tenderlens-procurement-workspace` (private)
- **Role / Track**: AI / SDE (`A5`)
- **Status**: `COMPLETE`
- **Implementation Commit SHA**: `575adb84e4bc15784266b18b5dde6d32ea7b7369`
- **AI-Assisted Build Attribution**: Engineered with Antigravity AI coding assistance; all ingested OCDS counts, retrieval metrics, extraction evaluations, unit/integration tests, and Playwright UI screenshot verified directly from repository outputs.

## Grounded Resume Bullets (<= 115 chars each)

1. `Built FastAPI/SQLite OCDS workspace indexing 350 UK notices with versioned upsert & XSS/prompt sanitization` (107 chars)
2. `Evaluated BM25 vs MiniLM/FAISS vs RRF on 70 held-out cases: BM25 0.6284 nDCG@10 (33.64ms p95), RRF 0.5275` (104 chars)
3. `Verified cited eligibility (100% citation/UNKNOWN on 72 missing fields, 0% false-eligible) & 4 pytest + E2E UI` (110 chars)

## Traceable Evidence & Artifacts

- **Dataset & License**: `reports/data_card.md` — UK Contracts Finder OCDS Public Notices (`Open Government Licence v3.0`), `400` raw releases (`SHA-256: 208ec46644a71e7557ef5f897b5efb65108dfa74d9fb3d2ab2261ee5e3d197ba`) -> `350` unique canonical notices (`15` duplicates skipped, `35` stale revisions ignored, `258` stale/awarded flagged, `34` missing-value `UNKNOWN`).
- **Benchmark (`N=70` untouched held-out, `30` dev split pre-tuning, `seed=42`)**: `reports/benchmark.json` & `reports/benchmark.md`:
  - `bm25`: `nDCG@10 = 0.6284`, `Recall@10 = 0.6674`, `MRR@10 = 0.8875`, `p95 = 33.64 ms`
  - `dense` (`all-MiniLM-L6-v2` + `FAISS IndexFlatIP` CPU): `nDCG@10 = 0.3905`, `Recall@10 = 0.4997`, `MRR@10 = 0.6692`, `p95 = 30.23 ms`
  - `hybrid` (weighted RRF): `nDCG@10 = 0.5275`, `Recall@10 = 0.6077`, `MRR@10 = 0.8423`, `p95 = 62.98 ms`
  - Extraction macro-F1 vs independent raw JSON truth (`N=70`): `1.0000`
  - Supported citation rate (`420/420`): `1.0000` | Omitted-field `UNKNOWN` preservation (`72/72`): `1.0000` | False-eligible rate (`0/70`): `0.0000`
- **Verification**: `reports/test_results.txt` (`ruff check .` 0 errors, `pytest -v` 4/4 passed in `12.65s`, Playwright E2E `cards=8, bench_rows=3, console_errors=0, page_errors=0`) & `reports/ui_dashboard.png`.
- **CI Workaround Note**: GitHub Actions workflow template is stored at `ci/github-actions-ci.yml` because the active `gh` OAuth token lacks `workflow` push scope.
