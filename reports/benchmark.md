# TenderLens Benchmark Report

- **Corpus**: `350` canonical UK Contracts Finder OCDS notices (`Open Government Licence v3.0`)
- **Evaluation Split**: `30` dev / `70` untouched held-out test cases (`seed=42`, built pre-tuning)
- **Embedding Model**: `sentence-transformers/all-MiniLM-L6-v2` (local cached CPU) + `FAISS IndexFlatIP`
- **Index Init Time / Peak Python Memory**: `7127.55 ms` / `103.19 MB`

## Held-Out Retrieval Comparison (N=70 queries)

| Mode | nDCG@10 | Recall@10 | MRR@10 | p50 Latency | p95 Latency |
|---|---:|---:|---:|---:|---:|
| `bm25` | 0.6284 | 0.6674 | 0.8875 | 27.72 ms | 33.64 ms |
| `dense` | 0.3905 | 0.4997 | 0.6692 | 25.44 ms | 30.23 ms |
| `hybrid` | 0.5275 | 0.6077 | 0.8423 | 38.17 ms | 62.98 ms |

## Held-Out Field Extraction & Citation Safety (N=70 notices)

- **Field Exact Match**: Stage=`1.0000`, CPV=`1.0000`, Value Status=`1.0000`, SME Flag=`1.0000`
- **Certifications Extraction F1**: `1.0000`
- **Overall Field Macro-F1**: `1.0000`
- **Supported Citation Rate**: `1.0000` (`420/420` criteria with source excerpt & OCDS link)
- **Missing Field UNKNOWN Rate**: `1.0000` (`72/72` omitted fields preserved as `UNKNOWN`)
- **False Eligible Rate**: `0.0000` (`0/70`)

## Documented Failure Modes & Limits
- Notices lacking CPV classification codes rely purely on text description tokens and cannot match CPV prefix rules (marked UNKNOWN).
- Free-text accreditation requirements outside the regex pattern table (CERT_PATTERNS) evaluate as UNKNOWN so full tender documents still require human review.
- Bounded 350-canonical-notice Contracts Finder sample does not cover closed portal-only attachments behind buyer e-tendering logins.
