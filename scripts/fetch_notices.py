"""Fetch documented sample of public UK Contracts Finder OCDS notices and cache local open embedding model."""

from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path

import httpx
from sentence_transformers import SentenceTransformer

ROOT = Path(__file__).resolve().parents[1]


def fetch_ocds_pages(start_url: str, max_pages: int = 2) -> list[dict]:
    releases: list[dict] = []
    url: str | None = start_url
    with httpx.Client(timeout=30.0, headers={"User-Agent": "TenderLens-Research/0.1 (public-ocds-eval)"}) as client:
        for _ in range(max_pages):
            if not url:
                break
            resp = client.get(url)
            resp.raise_for_status()
            payload = resp.json()
            releases.extend(payload.get("releases", []))
            url = payload.get("links", {}).get("next")
            time.sleep(0.5)
    return releases


def main() -> None:
    raw_dir = ROOT / "data" / "raw"
    raw_dir.mkdir(parents=True, exist_ok=True)

    # Fetch 200 latest tender-stage notices + 200 latest mixed notices (captures updates/awards/revisions)
    r_tender = fetch_ocds_pages(
        "https://www.contractsfinder.service.gov.uk/Published/Notices/OCDS/Search?limit=100&stages=tender",
        max_pages=2,
    )
    r_all = fetch_ocds_pages(
        "https://www.contractsfinder.service.gov.uk/Published/Notices/OCDS/Search?limit=100",
        max_pages=2,
    )
    combined = r_tender + r_all
    out_file = raw_dir / "ocds_notices_raw.json"
    out_file.write_text(json.dumps({"releases": combined}, indent=2), encoding="utf-8")
    sha = hashlib.sha256(out_file.read_bytes()).hexdigest()
    print(f"Saved {len(combined)} raw OCDS releases ({out_file.stat().st_size:,} bytes, SHA256={sha})", flush=True)

    model_dir = ROOT / "artifacts" / "st_model"
    if not (model_dir / "modules.json").exists():
        print("Downloading and caching sentence-transformers/all-MiniLM-L6-v2 locally...", flush=True)
        model = SentenceTransformer("sentence-transformers/all-MiniLM-L6-v2")
        model.save(str(model_dir))
        print(f"Cached embedding model -> {model_dir}", flush=True)


if __name__ == "__main__":
    main()
