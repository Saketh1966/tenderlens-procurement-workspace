"""SQLite storage for canonical versioned notices, watchlist, and operator review trail."""

from __future__ import annotations

import json
import sqlite3
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from source.tenderlens.schemas import ExtractedNotice


def utc_now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class TenderStorage:
    """Thread-safe SQLite store for canonical OCDS notices, version history, and watchlist reviews."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path), timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS notices (
                    canonical_id TEXT PRIMARY KEY,
                    release_id TEXT NOT NULL,
                    version_num INTEGER NOT NULL,
                    content_hash TEXT NOT NULL,
                    published_date TEXT NOT NULL,
                    stage TEXT NOT NULL,
                    title TEXT NOT NULL,
                    description_clean TEXT NOT NULL,
                    buyer_name TEXT NOT NULL,
                    cpv_code TEXT NOT NULL,
                    cpv_description TEXT NOT NULL,
                    value_gbp REAL,
                    value_status TEXT NOT NULL,
                    submission_deadline TEXT NOT NULL,
                    is_stale_deadline INTEGER NOT NULL,
                    sme_suitable TEXT NOT NULL,
                    region TEXT NOT NULL,
                    procedure_type TEXT NOT NULL,
                    required_certifications_json TEXT NOT NULL,
                    source_url TEXT NOT NULL,
                    unsafe_content_stripped INTEGER NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS notice_versions (
                    version_id TEXT PRIMARY KEY,
                    canonical_id TEXT NOT NULL,
                    version_num INTEGER NOT NULL,
                    release_id TEXT NOT NULL,
                    content_hash TEXT NOT NULL,
                    published_date TEXT NOT NULL,
                    title TEXT NOT NULL,
                    ingested_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS watchlist (
                    canonical_id TEXT PRIMARY KEY,
                    status TEXT NOT NULL DEFAULT 'shortlisted',
                    reviewer TEXT,
                    note TEXT,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS watchlist_audit (
                    audit_id TEXT PRIMARY KEY,
                    idempotency_key TEXT UNIQUE,
                    canonical_id TEXT NOT NULL,
                    status TEXT NOT NULL,
                    reviewer TEXT NOT NULL,
                    note TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                """
            )

    def upsert_notice(self, notice: ExtractedNotice) -> str:
        """Upsert canonical notice with version tracking & stale-update protection."""
        now = utc_now_iso()
        with self._connect() as conn:
            existing = conn.execute(
                "SELECT version_num, content_hash, published_date FROM notices WHERE canonical_id = ?",
                (notice.canonical_id,),
            ).fetchone()

            if existing:
                if existing["content_hash"] == notice.content_hash:
                    return "duplicate"
                if notice.published_date < existing["published_date"]:
                    return "stale_ignored"
                next_ver = int(existing["version_num"]) + 1
            else:
                next_ver = 1

            conn.execute(
                """
                INSERT INTO notices (
                    canonical_id, release_id, version_num, content_hash, published_date, stage,
                    title, description_clean, buyer_name, cpv_code, cpv_description,
                    value_gbp, value_status, submission_deadline, is_stale_deadline,
                    sme_suitable, region, procedure_type, required_certifications_json,
                    source_url, unsafe_content_stripped, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(canonical_id) DO UPDATE SET
                    release_id=excluded.release_id,
                    version_num=excluded.version_num,
                    content_hash=excluded.content_hash,
                    published_date=excluded.published_date,
                    stage=excluded.stage,
                    title=excluded.title,
                    description_clean=excluded.description_clean,
                    buyer_name=excluded.buyer_name,
                    cpv_code=excluded.cpv_code,
                    cpv_description=excluded.cpv_description,
                    value_gbp=excluded.value_gbp,
                    value_status=excluded.value_status,
                    submission_deadline=excluded.submission_deadline,
                    is_stale_deadline=excluded.is_stale_deadline,
                    sme_suitable=excluded.sme_suitable,
                    region=excluded.region,
                    procedure_type=excluded.procedure_type,
                    required_certifications_json=excluded.required_certifications_json,
                    source_url=excluded.source_url,
                    unsafe_content_stripped=excluded.unsafe_content_stripped,
                    updated_at=excluded.updated_at
                """,
                (
                    notice.canonical_id,
                    notice.release_id,
                    next_ver,
                    notice.content_hash,
                    notice.published_date,
                    notice.stage,
                    notice.title,
                    notice.description_clean,
                    notice.buyer_name,
                    notice.cpv_code,
                    notice.cpv_description,
                    notice.value_gbp,
                    notice.value_status,
                    notice.submission_deadline,
                    int(notice.is_stale_deadline),
                    notice.sme_suitable,
                    notice.region,
                    notice.procedure_type,
                    json.dumps(notice.required_certifications),
                    notice.source_url,
                    int(notice.unsafe_content_stripped),
                    now,
                ),
            )
            conn.execute(
                """
                INSERT INTO notice_versions (version_id, canonical_id, version_num, release_id, content_hash, published_date, title, ingested_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    f"ver-{uuid.uuid4().hex[:10]}",
                    notice.canonical_id,
                    next_ver,
                    notice.release_id,
                    notice.content_hash,
                    notice.published_date,
                    notice.title,
                    now,
                ),
            )
            return "updated" if existing else "inserted"

    def list_notices(self) -> list[ExtractedNotice]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM notices ORDER BY published_date DESC, canonical_id ASC").fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["required_certifications"] = json.loads(d.pop("required_certifications_json"))
            d["is_stale_deadline"] = bool(d["is_stale_deadline"])
            d["unsafe_content_stripped"] = bool(d["unsafe_content_stripped"])
            out.append(ExtractedNotice(**d))
        return out

    def get_notice(self, canonical_id: str) -> ExtractedNotice | None:
        with self._connect() as conn:
            r = conn.execute("SELECT * FROM notices WHERE canonical_id = ?", (canonical_id,)).fetchone()
        if not r:
            return None
        d = dict(r)
        d["required_certifications"] = json.loads(d.pop("required_certifications_json"))
        d["is_stale_deadline"] = bool(d["is_stale_deadline"])
        d["unsafe_content_stripped"] = bool(d["unsafe_content_stripped"])
        return ExtractedNotice(**d)

    def get_notice_versions(self, canonical_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM notice_versions WHERE canonical_id = ? ORDER BY version_num DESC", (canonical_id,)
            ).fetchall()
        return [dict(r) for r in rows]

    def update_watchlist(
        self,
        canonical_id: str,
        status: str,
        reviewer: str,
        note: str,
        idempotency_key: str | None = None,
    ) -> tuple[dict[str, Any] | None, bool]:
        now = utc_now_iso()
        with self._connect() as conn:
            notice = conn.execute("SELECT canonical_id, title FROM notices WHERE canonical_id = ?", (canonical_id,)).fetchone()
            if not notice:
                return None, False
            if idempotency_key:
                dup = conn.execute(
                    "SELECT * FROM watchlist_audit WHERE idempotency_key = ?", (idempotency_key,)
                ).fetchone()
                if dup:
                    w = conn.execute("SELECT * FROM watchlist WHERE canonical_id = ?", (canonical_id,)).fetchone()
                    return dict(w) if w else None, False

            conn.execute(
                """
                INSERT INTO watchlist (canonical_id, status, reviewer, note, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(canonical_id) DO UPDATE SET
                    status=excluded.status,
                    reviewer=excluded.reviewer,
                    note=excluded.note,
                    updated_at=excluded.updated_at
                """,
                (canonical_id, status, reviewer, note, now),
            )
            conn.execute(
                """
                INSERT INTO watchlist_audit (audit_id, idempotency_key, canonical_id, status, reviewer, note, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (f"wa-{uuid.uuid4().hex[:10]}", idempotency_key, canonical_id, status, reviewer, note, now),
            )
            w = conn.execute("SELECT * FROM watchlist WHERE canonical_id = ?", (canonical_id,)).fetchone()
        return dict(w), True

    def list_watchlist(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT w.*, n.title, n.buyer_name, n.value_gbp, n.submission_deadline, n.stage, n.source_url
                FROM watchlist w
                JOIN notices n USING (canonical_id)
                ORDER BY w.updated_at DESC
                """
            ).fetchall()
        return [dict(r) for r in rows]
