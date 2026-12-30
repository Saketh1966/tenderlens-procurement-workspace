"""Deterministic OCDS field extraction, HTML/injection sanitization, versioning, and data card."""

from __future__ import annotations

import hashlib
import json
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from bs4 import BeautifulSoup

from source.tenderlens.config import TenderLensConfig
from source.tenderlens.schemas import ExtractedNotice
from source.tenderlens.storage import TenderStorage

CERT_PATTERNS = {
    "ISO 27001": re.compile(r"\bISO[\s/-]?27001\b", re.I),
    "ISO 9001": re.compile(r"\bISO[\s/-]?9001\b", re.I),
    "ISO 14001": re.compile(r"\bISO[\s/-]?14001\b", re.I),
    "Cyber Essentials": re.compile(r"\bCyber\s+Essentials(?:\s+Plus)?\b", re.I),
    "SSIP": re.compile(r"\bSSIP\b", re.I),
    "CHAS": re.compile(r"\bCHAS\b", re.I),
    "DBS": re.compile(r"\bDBS\s+(?:check|clearance|disclosure)\b", re.I),
    "G-Cloud": re.compile(r"\bG-?Cloud\b", re.I),
}

UNSAFE_INJECTION_RE = re.compile(
    r"(?:javascript:|onerror\s*=|onload\s*=|ignore\s+previous\s+instructions|<\s*script|<\s*iframe)",
    re.I,
)

DEADLINE_TEXT_RE = re.compile(r"\b(20\d{2}-\d{2}-\d{2})\b")


def sanitize_external_text(raw: str | None) -> tuple[str, bool]:
    """Strip HTML tags, scripts, and prompt/XSS patterns cleanly."""
    if not raw:
        return "", False
    had_unsafe = bool(UNSAFE_INJECTION_RE.search(raw)) or ("<" in raw and ">" in raw)
    soup = BeautifulSoup(raw, "html.parser")
    for tag in soup(["script", "style", "iframe", "object"]):
        tag.decompose()
    cleaned = soup.get_text(" ", strip=True)
    cleaned = re.sub(r"(?i)ignore\s+previous\s+instructions.*", "[FILTERED]", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned, had_unsafe


def extract_notice_fields(
    release: dict[str, Any],
    reference_ts: datetime | None = None,
) -> ExtractedNotice:
    """Deterministically parse OCDS release into schema-validated ExtractedNotice with UNKNOWN defaults."""
    ref_dt = reference_ts or datetime.now(UTC)
    ocid = str(release.get("ocid") or "").strip()
    rel_id = str(release.get("id") or ocid).strip()
    if not ocid:
        raise ValueError("OCDS release missing canonical ocid")

    pub_date = str(release.get("date") or "")[:19] or "1970-01-01T00:00:00"
    tags = release.get("tag") or []
    stage = str(tags[0]) if tags else "UNKNOWN"

    tender = release.get("tender") or {}
    raw_title = str(tender.get("title") or "Untitled Notice")
    raw_desc = str(tender.get("description") or "")
    title, u1 = sanitize_external_text(raw_title)
    desc, u2 = sanitize_external_text(raw_desc)
    unsafe_stripped = u1 or u2

    # Buyer name from parties or buyer block
    buyer_name = "UNKNOWN"
    buyer_block = release.get("buyer") or {}
    if buyer_block.get("name"):
        buyer_name, _ = sanitize_external_text(str(buyer_block["name"]))
    else:
        for p in release.get("parties") or []:
            roles = p.get("roles") or []
            if "buyer" in roles or not roles:
                name_cand = p.get("name") or (p.get("identifier") or {}).get("legalName")
                if name_cand:
                    buyer_name, _ = sanitize_external_text(str(name_cand))
                    break

    cls = tender.get("classification") or {}
    cpv_code = str(cls.get("id") or "UNKNOWN").strip() or "UNKNOWN"
    cpv_desc = str(cls.get("description") or "UNKNOWN").strip() or "UNKNOWN"

    # Value extraction
    val_block = tender.get("value") or {}
    amount = val_block.get("amount")
    if amount is None and release.get("awards"):
        amount = (release["awards"][0].get("value") or {}).get("amount")
    try:
        val_gbp = float(amount) if amount is not None and float(amount) > 0 else None
    except (TypeError, ValueError):
        val_gbp = None
    val_status = "KNOWN" if val_gbp is not None else "UNKNOWN"

    # Deadline extraction & stale detection
    tp = tender.get("tenderPeriod") or {}
    end_raw = tp.get("endDate")
    if end_raw:
        deadline_str = str(end_raw)[:19]
    else:
        m = DEADLINE_TEXT_RE.search(desc)
        deadline_str = f"{m.group(1)}T23:59:59" if m else "UNKNOWN"

    is_stale = False
    if deadline_str != "UNKNOWN":
        try:
            dl_dt = datetime.fromisoformat(deadline_str.replace("Z", "")).replace(tzinfo=UTC)
            is_stale = dl_dt < ref_dt
        except ValueError:
            is_stale = False
    if str(tender.get("status") or "").lower() == "complete" or "award" in tags:
        is_stale = True

    # SME suitability (explicit UNKNOWN when omitted!)
    suit = tender.get("suitability") or {}
    if suit.get("sme") is True:
        sme_flag = "YES"
    elif suit.get("sme") is False:
        sme_flag = "NO"
    else:
        sme_flag = "UNKNOWN"

    # Delivery region
    region = "UNKNOWN"
    for item in tender.get("items") or []:
        for addr in item.get("deliveryAddresses") or []:
            parts = [addr.get("region"), addr.get("locality"), addr.get("postalCode"), addr.get("countryName")]
            joined = ", ".join(str(x).strip() for x in parts if x)
            if joined:
                region, _ = sanitize_external_text(joined)
                break
        if region != "UNKNOWN":
            break
    if region == "UNKNOWN":
        for p in release.get("parties") or []:
            addr = p.get("address") or {}
            parts = [addr.get("region"), addr.get("locality"), addr.get("countryName")]
            joined = ", ".join(str(x).strip() for x in parts if x)
            if joined:
                region, _ = sanitize_external_text(joined)
                break

    proc = str(tender.get("procurementMethodDetails") or tender.get("procurementMethod") or "UNKNOWN")

    # Certifications
    full_txt = f"{title} {desc}"
    certs = sorted([cname for cname, pat in CERT_PATTERNS.items() if pat.search(full_txt)])

    # Source URL
    src_url = f"https://www.contractsfinder.service.gov.uk/Notice/{rel_id}"
    for doc in tender.get("documents") or []:
        if doc.get("url"):
            src_url = str(doc["url"])
            break

    content_payload = json.dumps(
        {
            "title": title,
            "desc": desc,
            "stage": stage,
            "val": val_gbp,
            "deadline": deadline_str,
            "cpv": cpv_code,
            "sme": sme_flag,
        },
        sort_keys=True,
    )
    content_hash = hashlib.sha256(content_payload.encode("utf-8")).hexdigest()[:24]

    return ExtractedNotice(
        canonical_id=ocid,
        release_id=rel_id,
        content_hash=content_hash,
        published_date=pub_date,
        stage=stage,
        title=title,
        description_clean=desc,
        buyer_name=buyer_name,
        cpv_code=cpv_code,
        cpv_description=cpv_desc,
        value_gbp=val_gbp,
        value_status=val_status,
        submission_deadline=deadline_str,
        is_stale_deadline=is_stale,
        sme_suitable=sme_flag,
        region=region,
        procedure_type=proc,
        required_certifications=certs,
        source_url=src_url,
        unsafe_content_stripped=unsafe_stripped,
    )


def ingest_ocds_file(
    raw_json_path: str | Path,
    storage: TenderStorage,
    reference_ts: datetime | None = None,
) -> dict[str, Any]:
    p = Path(raw_json_path)
    payload = json.loads(p.read_text(encoding="utf-8"))
    releases = payload.get("releases", [])
    counts = {"inserted": 0, "updated": 0, "duplicate": 0, "stale_ignored": 0}
    for rel in releases:
        notice = extract_notice_fields(rel, reference_ts=reference_ts)
        status = storage.upsert_notice(notice)
        counts[status] += 1

    notices = storage.list_notices()
    return {
        "source_file": p.name,
        "source_size_bytes": p.stat().st_size,
        "source_sha256": hashlib.sha256(p.read_bytes()).hexdigest(),
        "ingested_at_utc": datetime.now(UTC).isoformat(timespec="seconds"),
        "raw_releases_read": len(releases),
        "canonical_notices_stored": len(notices),
        "upsert_counts": counts,
        "missing_value_unknown": sum(1 for n in notices if n.value_status == "UNKNOWN"),
        "missing_deadline_unknown": sum(1 for n in notices if n.submission_deadline == "UNKNOWN"),
        "missing_sme_unknown": sum(1 for n in notices if n.sme_suitable == "UNKNOWN"),
        "stale_or_awarded_notices": sum(1 for n in notices if n.is_stale_deadline),
        "unsafe_content_stripped_count": sum(1 for n in notices if n.unsafe_content_stripped),
    }


def write_data_card(audit: dict[str, Any], config: TenderLensConfig, out_path: str | Path) -> Path:
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    md = f"""# TenderLens Data Card — UK Contracts Finder OCDS

## Source & License
- **Dataset**: {config.dataset.name}
- **Documentation**: {config.dataset.docs_url}
- **OCDS API**: {config.dataset.api_url}
- **License**: {config.dataset.license} ({config.dataset.license_url})
- **Ingestion Timestamp (UTC)**: `{audit['ingested_at_utc']}`
- **Raw Sample File**: `{audit['source_file']}` ({audit['source_size_bytes']:,} bytes)
- **Raw SHA-256**: `{audit['source_sha256']}`

## Ingestion, Deduplication & Unknown-Field Audit
- **Raw OCDS Releases Fetched**: `{audit['raw_releases_read']}`
- **Canonical Unique Notices (`ocid`)**: `{audit['canonical_notices_stored']}`
- **Upsert Breakdown**: inserted=`{audit['upsert_counts']['inserted']}`, version_updated=`{audit['upsert_counts']['updated']}`, duplicate_skipped=`{audit['upsert_counts']['duplicate']}`, stale_ignored=`{audit['upsert_counts']['stale_ignored']}`
- **Missing Value (`UNKNOWN`)**: `{audit['missing_value_unknown']}`
- **Missing Submission Deadline (`UNKNOWN`)**: `{audit['missing_deadline_unknown']}`
- **Missing SME Flag (`UNKNOWN`)**: `{audit['missing_sme_unknown']}`
- **Stale / Completed / Awarded Notices Flagged**: `{audit['stale_or_awarded_notices']}`
- **Notices With HTML/Unsafe Patterns Sanitized**: `{audit['unsafe_content_stripped_count']}`

## Scope & Safety Disclaimers
- Bounded public OCDS API sample; **no scraped private portals and no automated tender submission**.
- Missing criteria explicitly evaluate to `UNKNOWN` rather than inferred eligibility.
"""
    out.write_text(md, encoding="utf-8")
    return out
