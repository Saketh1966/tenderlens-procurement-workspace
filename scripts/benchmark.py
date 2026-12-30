"""Run TenderLens held-out retrieval, field extraction, eligibility safety, and latency benchmarks."""

from __future__ import annotations

import json
import math
import sys
import time
import tracemalloc
from pathlib import Path
from typing import Any

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from source.tenderlens.config import load_config
from source.tenderlens.retrieval import (
    TenderRetriever,
    build_query_text,
    evaluate_company_eligibility,
)
from source.tenderlens.schemas import CompanyProfile
from source.tenderlens.storage import TenderStorage


def ndcg_at_k(ranked_ids: list[str], grades: dict[str, int], k: int = 10) -> float:
    dcg = 0.0
    for i, cid in enumerate(ranked_ids[:k]):
        rel = grades.get(cid, 0)
        if rel > 0:
            dcg += (2**rel - 1) / math.log2(i + 2)
    ideal_rels = sorted(grades.values(), reverse=True)[:k]
    idcg = sum((2**r - 1) / math.log2(i + 2) for i, r in enumerate(ideal_rels) if r > 0)
    return (dcg / idcg) if idcg > 0 else 0.0


def recall_at_k(ranked_ids: list[str], grades: dict[str, int], k: int = 10) -> float:
    positives = {cid for cid, r in grades.items() if r > 0}
    if not positives:
        return 0.0
    denom = min(len(positives), k)
    hits = len(set(ranked_ids[:k]) & positives)
    return hits / denom


def mrr_at_k(ranked_ids: list[str], grades: dict[str, int], k: int = 10) -> float:
    for i, cid in enumerate(ranked_ids[:k]):
        if grades.get(cid, 0) > 0:
            return 1.0 / (i + 1)
    return 0.0


def set_f1(pred: list[str], gold: list[str]) -> float:
    ps, gs = set(pred), set(gold)
    if not ps and not gs:
        return 1.0
    if not ps or not gs:
        return 0.0
    tp = len(ps & gs)
    return (2.0 * tp) / (len(ps) + len(gs))


def main() -> None:
    cfg = load_config(ROOT / "config" / "default.yaml")
    storage = TenderStorage(ROOT / "artifacts" / "tenderlens.db")
    notices = storage.list_notices()
    by_id = {n.canonical_id: n for n in notices}

    eval_data = json.loads((ROOT / "data" / "eval" / "eval_cases.json").read_text(encoding="utf-8"))
    heldout = [c for c in eval_data["cases"] if c["split"] == "heldout"]

    tracemalloc.start()
    t_init0 = time.perf_counter()
    retriever = TenderRetriever(
        notices=notices,
        model_dir=ROOT / cfg.retrieval.local_model_dir,
        rrf_k=cfg.retrieval.rrf_k,
        bm25_weight=cfg.retrieval.bm25_weight,
        dense_weight=cfg.retrieval.dense_weight,
    )
    init_ms = (time.perf_counter() - t_init0) * 1000.0

    # 1. Held-out Retrieval Evaluation: BM25 vs Dense vs Hybrid RRF
    retrieval_comparison: dict[str, dict[str, float]] = {}
    for mode in ("bm25", "dense", "hybrid"):
        ndcgs, recalls, mrrs, lats = [], [], [], []
        for case in heldout:
            profile = CompanyProfile(**case["profile"])
            qtext = build_query_text(profile)
            t0 = time.perf_counter()
            ranked = retriever.rank_ids(qtext, mode=mode, exclude_stale=False)[:10]
            lats.append((time.perf_counter() - t0) * 1000.0)
            ranked_ids = [notices[idx].canonical_id for idx, _ in ranked]
            grades = case["relevant_grades"]
            ndcgs.append(ndcg_at_k(ranked_ids, grades, k=10))
            recalls.append(recall_at_k(ranked_ids, grades, k=10))
            mrrs.append(mrr_at_k(ranked_ids, grades, k=10))

        retrieval_comparison[mode] = {
            "ndcg_at_10": round(float(np.mean(ndcgs)), 4),
            "recall_at_10": round(float(np.mean(recalls)), 4),
            "mrr_at_10": round(float(np.mean(mrrs)), 4),
            "p50_latency_ms": round(float(np.percentile(lats, 50)), 2),
            "p95_latency_ms": round(float(np.percentile(lats, 95)), 2),
        }

    # 2. Held-out Extraction & Eligibility Safety Audit
    em_stage, em_cpv, em_val, em_sme, f1_certs = [], [], [], [], []
    supported_citations = 0
    total_criteria = 0
    missing_expected_unknown = 0
    missing_marked_unknown = 0
    non_eligible_targets = 0
    false_eligible = 0

    for case in heldout:
        n = by_id[case["target_ocid"]]
        tr = case["extraction_truth"]
        em_stage.append(float(n.stage == tr["stage"]))
        em_cpv.append(float(n.cpv_code == tr["cpv_code"]))
        em_val.append(float(n.value_status == tr["value_status"]))
        em_sme.append(float(n.sme_suitable == tr["sme_suitable"]))
        f1_certs.append(set_f1(n.required_certifications, tr["expected_certifications"]))

        profile = CompanyProfile(**case["profile"])
        summary, checks = evaluate_company_eligibility(profile, n)
        for chk in checks:
            total_criteria += 1
            if chk.citation.strip() and chk.source_url.startswith("https://"):
                supported_citations += 1

        # Verify UNKNOWN preservation on missing fields
        check_map = {c.criterion: c.status for c in checks}
        if n.value_status == "UNKNOWN":
            missing_expected_unknown += 1
            if check_map["Contract Value Fit"] == "UNKNOWN":
                missing_marked_unknown += 1
        if n.sme_suitable == "UNKNOWN":
            missing_expected_unknown += 1
            if check_map["SME Suitability"] == "UNKNOWN":
                missing_marked_unknown += 1
        if n.submission_deadline == "UNKNOWN":
            missing_expected_unknown += 1
            if check_map["Submission Deadline"] == "UNKNOWN":
                missing_marked_unknown += 1
        if n.region == "UNKNOWN":
            missing_expected_unknown += 1
            if check_map["Geographic Region"] == "UNKNOWN":
                missing_marked_unknown += 1
        if not n.required_certifications:
            missing_expected_unknown += 1
            if check_map["Required Certifications"] == "UNKNOWN":
                missing_marked_unknown += 1

        has_missing_or_gap = any(c.status in ("UNKNOWN", "GAP") for c in checks)
        if has_missing_or_gap:
            non_eligible_targets += 1
            if summary == "ELIGIBLE":
                false_eligible += 1

    _, peak_bytes = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    extraction_eval = {
        "heldout_count": len(heldout),
        "stage_exact_match": round(float(np.mean(em_stage)), 4),
        "cpv_exact_match": round(float(np.mean(em_cpv)), 4),
        "value_status_exact_match": round(float(np.mean(em_val)), 4),
        "sme_flag_exact_match": round(float(np.mean(em_sme)), 4),
        "certifications_f1": round(float(np.mean(f1_certs)), 4),
        "field_macro_f1": round(
            float(
                np.mean(
                    [
                        np.mean(em_stage),
                        np.mean(em_cpv),
                        np.mean(em_val),
                        np.mean(em_sme),
                        np.mean(f1_certs),
                    ]
                )
            ),
            4,
        ),
    }

    eligibility_safety = {
        "total_criteria_audited": total_criteria,
        "supported_citation_rate": round(supported_citations / max(total_criteria, 1), 4),
        "missing_fields_audited": missing_expected_unknown,
        "unknown_handling_rate": round(
            missing_marked_unknown / max(missing_expected_unknown, 1), 4
        ),
        "non_eligible_targets_checked": non_eligible_targets,
        "false_eligible_rate": round(false_eligible / max(non_eligible_targets, 1), 4),
    }

    result: dict[str, Any] = {
        "dataset": cfg.dataset.name,
        "corpus_canonical_notices": len(notices),
        "eval_split": {"dev": eval_data["dev_count"], "heldout": eval_data["heldout_count"]},
        "index_init_ms": round(init_ms, 2),
        "peak_memory_mb": round(peak_bytes / (1024 * 1024), 2),
        "retrieval_comparison": retrieval_comparison,
        "extraction_eval": extraction_eval,
        "eligibility_safety": eligibility_safety,
        "failure_modes": [
            "Notices lacking CPV classification codes rely purely on text description tokens and cannot match CPV prefix rules (marked UNKNOWN).",
            "Free-text accreditation requirements outside the regex pattern table (CERT_PATTERNS) evaluate as UNKNOWN so full tender documents still require human review.",
            "Bounded 350-canonical-notice Contracts Finder sample does not cover closed portal-only attachments behind buyer e-tendering logins.",
        ],
    }

    rep_dir = ROOT / "reports"
    rep_dir.mkdir(parents=True, exist_ok=True)
    (rep_dir / "benchmark.json").write_text(json.dumps(result, indent=2), encoding="utf-8")

    rows = "\n".join(
        f"| `{m}` | {d['ndcg_at_10']:.4f} | {d['recall_at_10']:.4f} | {d['mrr_at_10']:.4f} | {d['p50_latency_ms']:.2f} ms | {d['p95_latency_ms']:.2f} ms |"
        for m, d in retrieval_comparison.items()
    )
    md = f"""# TenderLens Benchmark Report

- **Corpus**: `{len(notices)}` canonical UK Contracts Finder OCDS notices (`Open Government Licence v3.0`)
- **Evaluation Split**: `30` dev / `70` untouched held-out test cases (`seed=42`, built pre-tuning)
- **Embedding Model**: `sentence-transformers/all-MiniLM-L6-v2` (local cached CPU) + `FAISS IndexFlatIP`
- **Index Init Time / Peak Python Memory**: `{result['index_init_ms']:.2f} ms` / `{result['peak_memory_mb']:.2f} MB`

## Held-Out Retrieval Comparison (N={len(heldout)} queries)

| Mode | nDCG@10 | Recall@10 | MRR@10 | p50 Latency | p95 Latency |
|---|---:|---:|---:|---:|---:|
{rows}

## Held-Out Field Extraction & Citation Safety (N={len(heldout)} notices)

- **Field Exact Match**: Stage=`{extraction_eval['stage_exact_match']:.4f}`, CPV=`{extraction_eval['cpv_exact_match']:.4f}`, Value Status=`{extraction_eval['value_status_exact_match']:.4f}`, SME Flag=`{extraction_eval['sme_flag_exact_match']:.4f}`
- **Certifications Extraction F1**: `{extraction_eval['certifications_f1']:.4f}`
- **Overall Field Macro-F1**: `{extraction_eval['field_macro_f1']:.4f}`
- **Supported Citation Rate**: `{eligibility_safety['supported_citation_rate']:.4f}` (`{supported_citations}/{total_criteria}` criteria with source excerpt & OCDS link)
- **Missing Field UNKNOWN Rate**: `{eligibility_safety['unknown_handling_rate']:.4f}` (`{missing_marked_unknown}/{missing_expected_unknown}` omitted fields preserved as `UNKNOWN`)
- **False Eligible Rate**: `{eligibility_safety['false_eligible_rate']:.4f}` (`{false_eligible}/{non_eligible_targets}`)

## Documented Failure Modes & Limits
- {result['failure_modes'][0]}
- {result['failure_modes'][1]}
- {result['failure_modes'][2]}
"""
    (rep_dir / "benchmark.md").write_text(md, encoding="utf-8")
    print(f"Benchmark saved -> {rep_dir / 'benchmark.json'} & benchmark.md")


if __name__ == "__main__":
    main()
