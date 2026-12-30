"""FastAPI backend for TenderLens SME Tender Intelligence."""

from __future__ import annotations

import json
import os
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, HTTPException, Query, Response
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from source.tenderlens.config import TenderLensConfig, get_project_root, load_config
from source.tenderlens.ingest import extract_notice_fields
from source.tenderlens.retrieval import (
    TenderRetriever,
    export_comparison_csv,
    export_comparison_json,
)
from source.tenderlens.schemas import (
    CompanyProfile,
    ExtractedNotice,
    SearchRequest,
    WatchlistReviewRequest,
)
from source.tenderlens.storage import TenderStorage


class ExportRequest(BaseModel):
    profile: CompanyProfile
    mode: Literal["bm25", "dense", "hybrid"] = "hybrid"
    top_k: int = Field(default=10, ge=1, le=50)
    exclude_stale: bool = False
    format: Literal["csv", "json"] = "csv"


class SanitizePreviewRequest(BaseModel):
    raw_ocds_release: dict[str, Any]


class AppState:
    def __init__(self) -> None:
        self.root: Path = get_project_root()
        self.config: TenderLensConfig = load_config()
        db_override = os.getenv("TENDERLENS_DB_PATH")
        self.db_path = Path(db_override) if db_override else (self.root / "artifacts" / "tenderlens.db")
        self.storage = TenderStorage(self.db_path)
        self._retriever: TenderRetriever | None = None

    def get_retriever(self, refresh: bool = False) -> TenderRetriever:
        if self._retriever is None or refresh:
            notices = self.storage.list_notices()
            model_dir = self.root / self.config.retrieval.local_model_dir
            self._retriever = TenderRetriever(
                notices=notices,
                model_dir=model_dir,
                rrf_k=self.config.retrieval.rrf_k,
                bm25_weight=self.config.retrieval.bm25_weight,
                dense_weight=self.config.retrieval.dense_weight,
            )
        return self._retriever


state = AppState()


@asynccontextmanager
async def lifespan(_: FastAPI):
    state.get_retriever()
    yield


app = FastAPI(
    title="TenderLens — SME Tender Intelligence",
    description=(
        "Advisory procurement intelligence on public UK Contracts Finder OCDS notices. "
        "No automated bid submission; missing fields remain UNKNOWN."
    ),
    version="0.1.0",
    lifespan=lifespan,
)

frontend_dir = get_project_root() / "frontend"
if (frontend_dir / "static").exists():
    app.mount("/static", StaticFiles(directory=str(frontend_dir / "static")), name="static")


@app.get("/", response_class=HTMLResponse)
def index() -> HTMLResponse:
    html_path = frontend_dir / "index.html"
    if not html_path.exists():
        raise HTTPException(status_code=404, detail="Frontend UI missing")
    return HTMLResponse(html_path.read_text(encoding="utf-8"))


@app.get("/favicon.ico", include_in_schema=False)
def favicon() -> Response:
    return Response(status_code=204)


@app.get("/api/health")
def health() -> dict[str, Any]:
    notices = state.storage.list_notices()
    return {
        "status": "ok",
        "notices_indexed": len(notices),
        "dataset": state.config.dataset.name,
        "license": state.config.dataset.license,
        "disclaimer": (
            "Advisory procurement screening only; does not submit bids or infer missing eligibility."
        ),
    }


@app.get("/api/summary")
def summary() -> dict[str, Any]:
    notices = state.storage.list_notices()
    watchlist = state.storage.list_watchlist()
    stages: dict[str, int] = {}
    cpv_divs: dict[str, int] = {}
    for n in notices:
        stages[n.stage] = stages.get(n.stage, 0) + 1
        div = n.cpv_code[:2] if n.cpv_code != "UNKNOWN" else "UNKNOWN"
        cpv_divs[div] = cpv_divs.get(div, 0) + 1

    top_cpv = sorted(cpv_divs.items(), key=lambda x: x[1], reverse=True)[:10]

    audit_file = state.root / "artifacts" / "ingest_audit.json"
    audit = json.loads(audit_file.read_text(encoding="utf-8")) if audit_file.exists() else {}

    bench_file = state.root / "reports" / "benchmark.json"
    benchmark = json.loads(bench_file.read_text(encoding="utf-8")) if bench_file.exists() else {}

    return {
        "total_canonical_notices": len(notices),
        "active_notices": sum(1 for n in notices if not n.is_stale_deadline),
        "stale_or_awarded_notices": sum(1 for n in notices if n.is_stale_deadline),
        "missing_value_unknown": sum(1 for n in notices if n.value_status == "UNKNOWN"),
        "missing_sme_unknown": sum(1 for n in notices if n.sme_suitable == "UNKNOWN"),
        "watchlist_count": len(watchlist),
        "stage_breakdown": stages,
        "top_cpv_divisions": [{"cpv_prefix": k, "count": v} for k, v in top_cpv],
        "ingest_audit": audit,
        "benchmark": benchmark,
    }


@app.get("/api/notices", response_model=list[ExtractedNotice])
def list_notices(
    exclude_stale: bool = False,
    stage: str | None = None,
    cpv_prefix: str | None = None,
    limit: int = Query(default=50, ge=1, le=400),
) -> list[ExtractedNotice]:
    notices = state.storage.list_notices()
    out: list[ExtractedNotice] = []
    for n in notices:
        if exclude_stale and n.is_stale_deadline:
            continue
        if stage and n.stage != stage:
            continue
        if cpv_prefix and not n.cpv_code.startswith(cpv_prefix):
            continue
        out.append(n)
        if len(out) >= limit:
            break
    return out


@app.get("/api/notices/{canonical_id}")
def get_notice_detail(canonical_id: str) -> dict[str, Any]:
    notice = state.storage.get_notice(canonical_id)
    if notice is None:
        raise HTTPException(status_code=404, detail=f"Notice '{canonical_id}' not found")
    versions = state.storage.get_notice_versions(canonical_id)
    return {"notice": notice.model_dump(), "versions": versions}


@app.post("/api/search")
def search_tenders(req: SearchRequest) -> dict[str, Any]:
    t0 = time.perf_counter()
    retriever = state.get_retriever()
    results = retriever.search(
        profile=req.profile,
        mode=req.mode,
        top_k=req.top_k,
        exclude_stale=req.exclude_stale,
    )
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    return {
        "mode": req.mode,
        "exclude_stale": req.exclude_stale,
        "latency_ms": round(elapsed_ms, 2),
        "count": len(results),
        "results": [r.model_dump() for r in results],
    }


@app.post("/api/export")
def export_comparison(req: ExportRequest) -> Response:
    retriever = state.get_retriever()
    results = retriever.search(
        profile=req.profile,
        mode=req.mode,
        top_k=req.top_k,
        exclude_stale=req.exclude_stale,
    )
    if req.format == "json":
        payload = export_comparison_json(results)
        return PlainTextResponse(
            payload,
            media_type="application/json",
            headers={"Content-Disposition": "attachment; filename=tenderlens_comparison.json"},
        )
    csv_text = export_comparison_csv(results)
    return PlainTextResponse(
        csv_text,
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=tenderlens_comparison.csv"},
    )


@app.post("/api/watchlist/{canonical_id}")
def update_watchlist(canonical_id: str, req: WatchlistReviewRequest) -> dict[str, Any]:
    record, created = state.storage.update_watchlist(
        canonical_id=canonical_id,
        status=req.status,
        reviewer=req.reviewer,
        note=req.note,
        idempotency_key=req.idempotency_key,
    )
    if record is None:
        raise HTTPException(status_code=404, detail=f"Notice '{canonical_id}' not found")
    return {"watchlist_item": record, "created": created}


@app.get("/api/watchlist")
def list_watchlist() -> dict[str, Any]:
    items = state.storage.list_watchlist()
    return {"count": len(items), "items": items}


@app.post("/api/preview-sanitize", response_model=ExtractedNotice)
def preview_sanitize(req: SanitizePreviewRequest) -> ExtractedNotice:
    return extract_notice_fields(req.raw_ocds_release)


@app.get("/api/report/ui-screenshot", include_in_schema=False)
def get_ui_screenshot() -> FileResponse:
    p = state.root / "reports" / "ui_dashboard.png"
    if not p.exists():
        raise HTTPException(status_code=404, detail="Screenshot not generated")
    return FileResponse(p)
