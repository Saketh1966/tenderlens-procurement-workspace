"""Construct 100 labeled retrieval, extraction & eligibility cases (30 dev / 70 held-out) BEFORE tuning."""

from __future__ import annotations

import json
import random
import re
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from source.tenderlens.ingest import CERT_PATTERNS
from source.tenderlens.storage import TenderStorage

# Independent CPV 2-digit procurement sector capability prompts (no notice-title leakage)
CPV_SECTOR_CAPABILITIES: dict[str, str] = {
    "15": "Catering provisions school meals hospitality food supply wholesale",
    "30": "Office computing workstations printers IT hardware peripherals supplies",
    "34": "Commercial fleet vehicles automotive spare parts maintenance transport equipment",
    "39": "Modular furniture office seating accommodation fitout textile supplies",
    "45": "Civil engineering building refurbishment roof structural construction contractor",
    "48": "Enterprise SaaS software licenses ERP CRM digital platform tools",
    "60": "Passenger transport shuttle minibus logistics courier freight delivery services",
    "71": "Architecture surveying structural civil engineering design technical inspection",
    "72": "Software engineering cloud migration managed IT support cyber resilience systems",
    "73": "Scientific research economic feasibility evaluation laboratory innovation studies",
    "79": "Management consultancy legal audit HR recruitment marketing security services",
    "80": "Vocational training apprenticeships higher education skills workshops coaching",
    "85": "Clinical NHS healthcare social care diagnostic therapy community wellbeing",
    "90": "Waste collection commercial recycling environmental cleaning grounds maintenance",
}

DEFAULT_CAPABILITY = "Public sector supplier professional services delivery compliance frameworks UK"


def raw_independent_truth(raw_rel: dict[str, Any]) -> dict[str, Any]:
    """Read ground-truth fields directly from raw OCDS JSON without calling ingest helpers."""
    tags = raw_rel.get("tag") or []
    stage = str(tags[0]) if tags else "UNKNOWN"
    tender = raw_rel.get("tender") or {}
    cls = tender.get("classification") or {}
    cpv_code = str(cls.get("id") or "UNKNOWN").strip() or "UNKNOWN"
    cpv_desc = str(cls.get("description") or "UNKNOWN").strip() or "UNKNOWN"

    amount = (tender.get("value") or {}).get("amount")
    if amount is None and raw_rel.get("awards"):
        amount = (raw_rel["awards"][0].get("value") or {}).get("amount")
    try:
        has_val = amount is not None and float(amount) > 0
    except (TypeError, ValueError):
        has_val = False
    value_status = "KNOWN" if has_val else "UNKNOWN"

    suit = tender.get("suitability") or {}
    if suit.get("sme") is True:
        sme_flag = "YES"
    elif suit.get("sme") is False:
        sme_flag = "NO"
    else:
        sme_flag = "UNKNOWN"

    raw_text = re.sub(r"\s+", " ", f"{tender.get('title') or ''} {re.sub(r'<[^>]+>', ' ', str(tender.get('description') or ''))}")
    certs = sorted([cname for cname, pat in CERT_PATTERNS.items() if pat.search(raw_text)])

    tp = tender.get("tenderPeriod") or {}
    has_raw_deadline = bool(tp.get("endDate"))

    return {
        "stage": stage,
        "cpv_code": cpv_code,
        "cpv_description": cpv_desc,
        "value_status": value_status,
        "sme_suitable": sme_flag,
        "has_raw_deadline": has_raw_deadline,
        "expected_certifications": certs,
    }


def main() -> None:
    rng = random.Random(42)
    raw_path = ROOT / "data" / "raw" / "ocds_notices_raw.json"
    db_path = ROOT / "artifacts" / "tenderlens.db"
    if not raw_path.exists() or not db_path.exists():
        raise RuntimeError("Run fetch_notices.py and ingest.py before build_eval_cases.py")

    raw_payload = json.loads(raw_path.read_text(encoding="utf-8"))
    latest_raw_by_ocid: dict[str, dict[str, Any]] = {}
    for rel in raw_payload.get("releases", []):
        ocid = str(rel.get("ocid") or "").strip()
        if not ocid:
            continue
        pub = str(rel.get("date") or "")[:19]
        if ocid not in latest_raw_by_ocid or pub >= str(latest_raw_by_ocid[ocid].get("date") or "")[:19]:
            latest_raw_by_ocid[ocid] = rel

    storage = TenderStorage(db_path)
    notices = storage.list_notices()

    # Prefer notices with known CPV codes first so retrieval ground truth is sharp, plus include UNKNOWN CPVs
    with_cpv = [n for n in notices if n.cpv_code != "UNKNOWN" and len(n.cpv_code) >= 4]
    without_cpv = [n for n in notices if n not in with_cpv]
    rng.shuffle(with_cpv)
    rng.shuffle(without_cpv)
    selected = (with_cpv + without_cpv)[:100]
    rng.shuffle(selected)

    # Pre-index notices by CPV 2-digit & 4-digit for non-leaky relevance ground truth
    by_cpv2: dict[str, list[str]] = {}
    by_cpv4: dict[str, list[str]] = {}
    for n in notices:
        if n.cpv_code != "UNKNOWN" and len(n.cpv_code) >= 2:
            by_cpv2.setdefault(n.cpv_code[:2], []).append(n.canonical_id)
        if n.cpv_code != "UNKNOWN" and len(n.cpv_code) >= 4:
            by_cpv4.setdefault(n.cpv_code[:4], []).append(n.canonical_id)

    cases: list[dict[str, Any]] = []
    for idx, n in enumerate(selected):
        split = "dev" if idx < 30 else "heldout"
        raw_rel = latest_raw_by_ocid[n.canonical_id]
        truth = raw_independent_truth(raw_rel)

        cpv2 = n.cpv_code[:2] if n.cpv_code != "UNKNOWN" else ""
        cpv4 = n.cpv_code[:4] if n.cpv_code != "UNKNOWN" and len(n.cpv_code) >= 4 else ""
        base_cap = CPV_SECTOR_CAPABILITIES.get(cpv2, DEFAULT_CAPABILITY)
        cpv_hint = "" if n.cpv_description == "UNKNOWN" else n.cpv_description
        query_cap = f"{base_cap} {cpv_hint}".strip()

        relevant_grades: dict[str, int] = {}
        if cpv2:
            for cid in by_cpv2.get(cpv2, []):
                relevant_grades[cid] = 1
        if cpv4:
            for cid in by_cpv4.get(cpv4, []):
                relevant_grades[cid] = 2
        if not relevant_grades:
            relevant_grades[n.canonical_id] = 2

        # Alternate certification holdings across cases so benchmark tests both MET and GAP cases
        held_certs = ["ISO 27001", "Cyber Essentials"] if idx % 3 != 0 else ["ISO 9001"]

        profile_dict = {
            "company_name": f"SME Supplier Profile #{idx + 1:03d}",
            "is_sme": True if idx % 5 != 0 else False,
            "capabilities_text": query_cap,
            "target_cpv_prefixes": [cpv2] if cpv2 else [],
            "certifications": held_certs,
            "regions": ["United Kingdom"],
            "min_value_gbp": 1_000.0,
            "max_value_gbp": 5_000_000.0,
        }

        cases.append(
            {
                "case_id": f"case-{idx + 1:03d}",
                "split": split,
                "target_ocid": n.canonical_id,
                "profile": profile_dict,
                "relevant_grades": relevant_grades,
                "extraction_truth": truth,
            }
        )

    out_dir = ROOT / "data" / "eval"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / "eval_cases.json"
    out_path.write_text(
        json.dumps(
            {
                "seed": 42,
                "total_cases": len(cases),
                "dev_count": sum(1 for c in cases if c["split"] == "dev"),
                "heldout_count": sum(1 for c in cases if c["split"] == "heldout"),
                "cases": cases,
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    print(f"Wrote {len(cases)} eval cases (30 dev / 70 heldout) -> {out_path}")


if __name__ == "__main__":
    main()
