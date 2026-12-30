"""Ingest Contracts Finder OCDS JSON into TenderLens SQLite store and generate data card."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from source.tenderlens.config import load_config
from source.tenderlens.ingest import ingest_ocds_file, write_data_card
from source.tenderlens.storage import TenderStorage


def main() -> None:
    cfg = load_config(ROOT / "config" / "default.yaml")
    raw_path = ROOT / "data" / "raw" / "ocds_notices_raw.json"
    if not raw_path.exists():
        raise FileNotFoundError(f"Raw OCDS notices not found at {raw_path}; run scripts/fetch_notices.py first.")

    db_path = ROOT / "artifacts" / "tenderlens.db"
    storage = TenderStorage(db_path)
    audit = ingest_ocds_file(raw_path, storage)

    audit_path = ROOT / "artifacts" / "ingest_audit.json"
    audit_path.parent.mkdir(parents=True, exist_ok=True)
    audit_path.write_text(json.dumps(audit, indent=2), encoding="utf-8")

    data_card_path = ROOT / "reports" / "data_card.md"
    write_data_card(audit, cfg, data_card_path)

    uc = audit["upsert_counts"]
    print(
        f"Ingest complete: unique_notices={audit['canonical_notices_stored']} "
        f"(inserted={uc['inserted']}, updated={uc['updated']}, "
        f"duplicates={uc['duplicate']}, stale_ignored={uc['stale_ignored']})"
    )


if __name__ == "__main__":
    main()
