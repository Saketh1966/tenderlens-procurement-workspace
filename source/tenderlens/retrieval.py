"""BM25, dense FAISS, and hybrid RRF retrieval plus cited eligibility evaluation."""

from __future__ import annotations

import csv
import io
import json
import re
from collections.abc import Iterable
from pathlib import Path

import faiss
import numpy as np
from rank_bm25 import BM25Okapi
from sentence_transformers import SentenceTransformer

from source.tenderlens.schemas import (
    CompanyProfile,
    EligibilityCriterionCheck,
    ExtractedNotice,
    TenderMatchResult,
)

_TOKEN_RE = re.compile(r"[a-z0-9]+")


def tokenize(text: str) -> list[str]:
    return _TOKEN_RE.findall(text.lower())


def notice_to_search_text(notice: ExtractedNotice) -> str:
    parts = [
        notice.title,
        notice.buyer_name,
        "" if notice.cpv_code == "UNKNOWN" else notice.cpv_code,
        "" if notice.cpv_description == "UNKNOWN" else notice.cpv_description,
        "" if notice.region == "UNKNOWN" else notice.region,
        " ".join(notice.required_certifications),
        notice.description_clean,
    ]
    return " | ".join(p.strip() for p in parts if p and p.strip())


def build_query_text(profile: CompanyProfile) -> str:
    parts = [
        profile.capabilities_text,
        " ".join(profile.target_cpv_prefixes),
        " ".join(profile.certifications),
        " ".join(profile.regions),
    ]
    return " ".join(p.strip() for p in parts if p and p.strip())


def _find_cert_snippet(text: str, cert: str) -> str:
    m = re.search(re.escape(cert), text, flags=re.IGNORECASE)
    if not m:
        return ""
    start = max(0, m.start() - 45)
    end = min(len(text), m.end() + 55)
    return text[start:end].replace("\n", " ").strip()


def evaluate_company_eligibility(
    profile: CompanyProfile,
    notice: ExtractedNotice,
) -> tuple[str, list[EligibilityCriterionCheck]]:
    checks: list[EligibilityCriterionCheck] = []
    url = notice.source_url

    # 1. SME suitability
    if notice.sme_suitable == "UNKNOWN":
        checks.append(
            EligibilityCriterionCheck(
                criterion="SME Suitability",
                status="UNKNOWN",
                citation="Notice omits tender.suitability.sme; treat suitability as UNKNOWN until verified.",
                source_url=url,
            )
        )
    elif notice.sme_suitable == "YES":
        checks.append(
            EligibilityCriterionCheck(
                criterion="SME Suitability",
                status="MET",
                citation="OCDS tender.suitability.sme is YES (marked suitable for SMEs).",
                source_url=url,
            )
        )
    elif profile.is_sme:
        checks.append(
            EligibilityCriterionCheck(
                criterion="SME Suitability",
                status="GAP",
                citation="OCDS tender.suitability.sme is NO while company profile is SME.",
                source_url=url,
            )
        )
    else:
        checks.append(
            EligibilityCriterionCheck(
                criterion="SME Suitability",
                status="MET",
                citation="Company profile is non-SME matching OCDS tender.suitability.sme=NO.",
                source_url=url,
            )
        )

    # 2. CPV alignment
    if notice.cpv_code == "UNKNOWN":
        checks.append(
            EligibilityCriterionCheck(
                criterion="CPV Sector Code",
                status="UNKNOWN",
                citation="Notice omits CPV classification code.",
                source_url=url,
            )
        )
    elif not profile.target_cpv_prefixes:
        checks.append(
            EligibilityCriterionCheck(
                criterion="CPV Sector Code",
                status="UNKNOWN",
                citation=f"Notice CPV {notice.cpv_code}; profile defines no target CPV prefixes.",
                source_url=url,
            )
        )
    elif any(notice.cpv_code.startswith(p.strip()) for p in profile.target_cpv_prefixes if p.strip()):
        checks.append(
            EligibilityCriterionCheck(
                criterion="CPV Sector Code",
                status="MET",
                citation=f"Notice CPV {notice.cpv_code} ({notice.cpv_description}) matches target prefix.",
                source_url=url,
            )
        )
    else:
        checks.append(
            EligibilityCriterionCheck(
                criterion="CPV Sector Code",
                status="GAP",
                citation=(
                    f"Notice CPV {notice.cpv_code} outside profile CPV prefixes "
                    f"{', '.join(profile.target_cpv_prefixes)}."
                ),
                source_url=url,
            )
        )

    # 3. Contract value range
    if notice.value_gbp is None or notice.value_status == "UNKNOWN":
        checks.append(
            EligibilityCriterionCheck(
                criterion="Contract Value Fit",
                status="UNKNOWN",
                citation=f"Notice omits contract value (value_status={notice.value_status}).",
                source_url=url,
            )
        )
    elif notice.value_gbp < profile.min_value_gbp or notice.value_gbp > profile.max_value_gbp:
        checks.append(
            EligibilityCriterionCheck(
                criterion="Contract Value Fit",
                status="GAP",
                citation=(
                    f"Notice value GBP {notice.value_gbp:,.0f} outside profile range "
                    f"[{profile.min_value_gbp:,.0f}, {profile.max_value_gbp:,.0f}]."
                ),
                source_url=url,
            )
        )
    else:
        checks.append(
            EligibilityCriterionCheck(
                criterion="Contract Value Fit",
                status="MET",
                citation=f"Notice value GBP {notice.value_gbp:,.0f} is within profile range.",
                source_url=url,
            )
        )

    # 4. Certifications / Accreditations
    if not notice.required_certifications:
        checks.append(
            EligibilityCriterionCheck(
                criterion="Required Certifications",
                status="UNKNOWN",
                citation="No explicit accreditation extracted from notice text; inspect tender pack.",
                source_url=url,
            )
        )
    else:
        prof_certs = {c.lower().strip() for c in profile.certifications if c.strip()}
        missing = [
            req for req in notice.required_certifications
            if not any(req.lower() in pc or pc in req.lower() for pc in prof_certs)
        ]
        if not missing:
            snippet = _find_cert_snippet(notice.description_clean, notice.required_certifications[0])
            checks.append(
                EligibilityCriterionCheck(
                    criterion="Required Certifications",
                    status="MET",
                    citation=(
                        f"Profile satisfies extracted certification(s): "
                        f"{', '.join(notice.required_certifications)}. Excerpt: '{snippet or notice.title}'."
                    ),
                    source_url=url,
                )
            )
        else:
            snippet = _find_cert_snippet(notice.description_clean, missing[0])
            checks.append(
                EligibilityCriterionCheck(
                    criterion="Required Certifications",
                    status="GAP",
                    citation=(
                        f"Missing extracted certification(s): {', '.join(missing)}. "
                        f"Excerpt: '{snippet or notice.title}'."
                    ),
                    source_url=url,
                )
            )

    # 5. Geographic / Region alignment
    if notice.region == "UNKNOWN":
        checks.append(
            EligibilityCriterionCheck(
                criterion="Geographic Region",
                status="UNKNOWN",
                citation="Notice does not declare a delivery region in OCDS fields.",
                source_url=url,
            )
        )
    elif not profile.regions:
        checks.append(
            EligibilityCriterionCheck(
                criterion="Geographic Region",
                status="UNKNOWN",
                citation=f"Notice region '{notice.region}'; company profile lists no target regions.",
                source_url=url,
            )
        )
    else:
        n_reg = notice.region.lower()
        p_regs = [r.lower().strip() for r in profile.regions if r.strip()]
        if (
            "united kingdom" in n_reg
            or "uk" in p_regs
            or "united kingdom" in p_regs
            or any(pr in n_reg or n_reg in pr for pr in p_regs)
        ):
            checks.append(
                EligibilityCriterionCheck(
                    criterion="Geographic Region",
                    status="MET",
                    citation=f"Notice region '{notice.region}' matches profile coverage.",
                    source_url=url,
                )
            )
        else:
            checks.append(
                EligibilityCriterionCheck(
                    criterion="Geographic Region",
                    status="GAP",
                    citation=(
                        f"Notice region '{notice.region}' outside profile regions "
                        f"{', '.join(profile.regions)}."
                    ),
                    source_url=url,
                )
            )

    # 6. Submission deadline currency
    if notice.submission_deadline == "UNKNOWN":
        checks.append(
            EligibilityCriterionCheck(
                criterion="Submission Deadline",
                status="UNKNOWN",
                citation="Notice omits tenderPeriod.endDate.",
                source_url=url,
            )
        )
    elif notice.is_stale_deadline:
        checks.append(
            EligibilityCriterionCheck(
                criterion="Submission Deadline",
                status="GAP",
                citation=f"Submission deadline/stage {notice.submission_deadline} ({notice.stage}) is elapsed/stale.",
                source_url=url,
            )
        )
    else:
        checks.append(
            EligibilityCriterionCheck(
                criterion="Submission Deadline",
                status="MET",
                citation=f"Active submission deadline: {notice.submission_deadline}.",
                source_url=url,
            )
        )

    statuses = {c.status for c in checks}
    if "GAP" in statuses:
        summary = "INELIGIBLE_GAP"
    elif "UNKNOWN" in statuses:
        summary = "NEEDS_REVIEW_UNKNOWN"
    else:
        summary = "ELIGIBLE"
    return summary, checks


class TenderRetriever:
    """Offline-capable BM25 + FAISS dense + Hybrid RRF notice retriever."""

    def __init__(
        self,
        notices: Iterable[ExtractedNotice],
        model_dir: str | Path | None = None,
        rrf_k: int = 60,
        bm25_weight: float = 0.45,
        dense_weight: float = 0.55,
    ) -> None:
        self.notices: list[ExtractedNotice] = list(notices)
        self.rrf_k = rrf_k
        self.bm25_weight = bm25_weight
        self.dense_weight = dense_weight

        self._texts = [notice_to_search_text(n) for n in self.notices]
        tokenized = [tokenize(t) or ["empty"] for t in self._texts]
        self._bm25 = BM25Okapi(tokenized) if self.notices else None

        self._model = self._load_embedding_model(model_dir)
        self._index = self._build_faiss_index(self._texts)

    @staticmethod
    def _load_embedding_model(model_dir: str | Path | None) -> SentenceTransformer:
        if model_dir is not None:
            p = Path(model_dir)
            if (p / "modules.json").exists():
                return SentenceTransformer(str(p), device="cpu", local_files_only=True)
        return SentenceTransformer("sentence-transformers/all-MiniLM-L6-v2", device="cpu", local_files_only=True)

    def _build_faiss_index(self, texts: list[str]) -> faiss.IndexFlatIP | None:
        if not texts:
            return None
        emb = self._model.encode(
            texts,
            batch_size=32,
            convert_to_numpy=True,
            normalize_embeddings=True,
            show_progress_bar=False,
        ).astype(np.float32)
        index = faiss.IndexFlatIP(emb.shape[1])
        index.add(emb)
        return index

    def rank_ids(self, query_text: str, mode: str = "hybrid", exclude_stale: bool = False) -> list[tuple[int, float]]:
        if not self.notices or self._bm25 is None or self._index is None:
            return []

        valid_indices = [
            i for i, n in enumerate(self.notices)
            if not (exclude_stale and n.is_stale_deadline)
        ]
        if not valid_indices:
            return []

        valid_set = set(valid_indices)
        q_tokens = tokenize(query_text) or ["procurement"]
        bm25_raw = self._bm25.get_scores(q_tokens)

        q_emb = self._model.encode(
            [query_text],
            convert_to_numpy=True,
            normalize_embeddings=True,
            show_progress_bar=False,
        ).astype(np.float32)
        dists, idxs = self._index.search(q_emb, len(self.notices))
        dense_raw = np.zeros(len(self.notices), dtype=np.float32)
        for d, idx in zip(dists[0], idxs[0]):
            if idx >= 0:
                dense_raw[idx] = float(d)

        if mode == "bm25":
            ranked = sorted(valid_indices, key=lambda i: float(bm25_raw[i]), reverse=True)
            return [(i, round(float(bm25_raw[i]), 6)) for i in ranked]

        if mode == "dense":
            ranked = sorted(valid_indices, key=lambda i: float(dense_raw[i]), reverse=True)
            return [(i, round(float(dense_raw[i]), 6)) for i in ranked]

        bm25_order = [int(i) for i in np.argsort(-bm25_raw) if int(i) in valid_set]
        dense_order = [int(i) for i in np.argsort(-dense_raw) if int(i) in valid_set]
        bm25_rank = {idx: r + 1 for r, idx in enumerate(bm25_order)}
        dense_rank = {idx: r + 1 for r, idx in enumerate(dense_order)}

        fused_scores: dict[int, float] = {}
        for i in valid_indices:
            fused_scores[i] = (
                self.bm25_weight / (self.rrf_k + bm25_rank[i])
                + self.dense_weight / (self.rrf_k + dense_rank[i])
            )
        ranked = sorted(valid_indices, key=lambda i: fused_scores[i], reverse=True)
        return [(i, round(fused_scores[i], 6)) for i in ranked]

    def search(
        self,
        profile: CompanyProfile,
        mode: str = "hybrid",
        top_k: int = 10,
        exclude_stale: bool = False,
    ) -> list[TenderMatchResult]:
        query_text = build_query_text(profile)
        ranked = self.rank_ids(query_text=query_text, mode=mode, exclude_stale=exclude_stale)[:top_k]
        results: list[TenderMatchResult] = []
        for rank_idx, (doc_idx, score) in enumerate(ranked, start=1):
            n = self.notices[doc_idx]
            summary, checklist = evaluate_company_eligibility(profile, n)
            results.append(
                TenderMatchResult(
                    canonical_id=n.canonical_id,
                    title=n.title,
                    buyer_name=n.buyer_name,
                    stage=n.stage,
                    rank=rank_idx,
                    score=score,
                    retrieval_mode=mode,
                    value_gbp=n.value_gbp,
                    submission_deadline=n.submission_deadline,
                    is_stale_deadline=n.is_stale_deadline,
                    sme_suitable=n.sme_suitable,
                    cpv_code=n.cpv_code,
                    eligibility_summary=summary,  # type: ignore[arg-type]
                    checklist=checklist,
                    source_url=n.source_url,
                )
            )
        return results


def export_comparison_csv(results: list[TenderMatchResult]) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        [
            "rank",
            "canonical_id",
            "title",
            "buyer_name",
            "stage",
            "retrieval_mode",
            "score",
            "cpv_code",
            "value_gbp",
            "submission_deadline",
            "is_stale_deadline",
            "sme_suitable",
            "eligibility_summary",
            "met_count",
            "gap_count",
            "unknown_count",
            "source_url",
        ]
    )
    for r in results:
        met_n = sum(1 for c in r.checklist if c.status == "MET")
        gap_n = sum(1 for c in r.checklist if c.status == "GAP")
        unk_n = sum(1 for c in r.checklist if c.status == "UNKNOWN")
        writer.writerow(
            [
                r.rank,
                r.canonical_id,
                r.title,
                r.buyer_name,
                r.stage,
                r.retrieval_mode,
                r.score,
                r.cpv_code,
                "" if r.value_gbp is None else f"{r.value_gbp:.2f}",
                r.submission_deadline,
                r.is_stale_deadline,
                r.sme_suitable,
                r.eligibility_summary,
                met_n,
                gap_n,
                unk_n,
                r.source_url,
            ]
        )
    return buf.getvalue()


def export_comparison_json(results: list[TenderMatchResult]) -> str:
    return json.dumps([r.model_dump() for r in results], indent=2)
