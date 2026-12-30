"""Pydantic schemas for normalized tenders, company profiles, eligibility citations, and watchlist."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class ExtractedNotice(BaseModel):
    canonical_id: str
    release_id: str
    version_num: int = 1
    content_hash: str
    published_date: str
    stage: str
    title: str
    description_clean: str
    buyer_name: str
    cpv_code: str = "UNKNOWN"
    cpv_description: str = "UNKNOWN"
    value_gbp: float | None = None
    value_status: Literal["KNOWN", "UNKNOWN"] = "UNKNOWN"
    submission_deadline: str = "UNKNOWN"
    is_stale_deadline: bool = False
    sme_suitable: Literal["YES", "NO", "UNKNOWN"] = "UNKNOWN"
    region: str = "UNKNOWN"
    procedure_type: str = "UNKNOWN"
    required_certifications: list[str] = Field(default_factory=list)
    source_url: str
    unsafe_content_stripped: bool = False


class CompanyProfile(BaseModel):
    company_name: str = Field(min_length=2, max_length=120)
    is_sme: bool = True
    capabilities_text: str = Field(min_length=3, max_length=1000)
    target_cpv_prefixes: list[str] = Field(default_factory=list)
    certifications: list[str] = Field(default_factory=list)
    regions: list[str] = Field(default_factory=lambda: ["United Kingdom"])
    min_value_gbp: float = Field(default=5_000.0, ge=0)
    max_value_gbp: float = Field(default=5_000_000.0, ge=0)


class EligibilityCriterionCheck(BaseModel):
    criterion: str
    status: Literal["MET", "GAP", "UNKNOWN"]
    citation: str
    source_url: str


class TenderMatchResult(BaseModel):
    canonical_id: str
    title: str
    buyer_name: str
    stage: str
    rank: int
    score: float
    retrieval_mode: str
    value_gbp: float | None
    submission_deadline: str
    is_stale_deadline: bool
    sme_suitable: str
    cpv_code: str
    eligibility_summary: Literal["ELIGIBLE", "NEEDS_REVIEW_UNKNOWN", "INELIGIBLE_GAP"]
    checklist: list[EligibilityCriterionCheck]
    source_url: str


class SearchRequest(BaseModel):
    profile: CompanyProfile
    mode: Literal["bm25", "dense", "hybrid"] = "hybrid"
    top_k: int = Field(default=10, ge=1, le=50)
    exclude_stale: bool = False


class WatchlistReviewRequest(BaseModel):
    status: Literal["shortlisted", "reviewing", "disqualified", "no_bid"]
    reviewer: str = Field(min_length=1, max_length=80)
    note: str = Field(default="", max_length=500)
    idempotency_key: str | None = Field(default=None, max_length=128)
