function badgeClass(status) {
  if (status === "MET" || status === "ELIGIBLE") return "badge badge-met";
  if (status === "GAP" || status === "INELIGIBLE_GAP") return "badge badge-gap";
  return "badge badge-unknown";
}

function escapeHtml(text) {
  const div = document.createElement("div");
  div.textContent = text == null ? "" : String(text);
  return div.innerHTML;
}

function getProfilePayload() {
  const splitList = (val) =>
    val.split(",").map((s) => s.trim()).filter(Boolean);

  return {
    profile: {
      company_name: document.getElementById("companyName").value.trim(),
      is_sme: document.getElementById("isSme").checked,
      capabilities_text: document.getElementById("capabilitiesText").value.trim(),
      target_cpv_prefixes: splitList(document.getElementById("cpvPrefixes").value),
      certifications: splitList(document.getElementById("certifications").value),
      regions: splitList(document.getElementById("regions").value),
      min_value_gbp: Number(document.getElementById("minValue").value || 0),
      max_value_gbp: Number(document.getElementById("maxValue").value || 5000000),
    },
    mode: document.getElementById("retrievalMode").value,
    top_k: Number(document.getElementById("topK").value || 8),
    exclude_stale: document.getElementById("excludeStale").checked,
  };
}

async function loadSummary() {
  const res = await fetch("/api/summary");
  const data = await res.json();
  document.getElementById("kpiTotal").textContent = data.total_canonical_notices ?? "0";
  document.getElementById("kpiActive").textContent = data.active_notices ?? "0";
  document.getElementById("kpiStale").textContent = data.stale_or_awarded_notices ?? "0";
  document.getElementById("kpiUnknownVal").textContent = data.missing_value_unknown ?? "0";
  document.getElementById("kpiWatchlist").textContent = data.watchlist_count ?? "0";

  const benchDiv = document.getElementById("benchmarkContainer");
  if (data.benchmark && data.benchmark.retrieval_comparison) {
    const rows = Object.entries(data.benchmark.retrieval_comparison).map(([mode, m]) => `
      <tr>
        <td><strong>${escapeHtml(mode.toUpperCase())}</strong></td>
        <td>${Number(m.ndcg_at_10).toFixed(4)}</td>
        <td>${Number(m.recall_at_10).toFixed(4)}</td>
        <td>${Number(m.mrr_at_10).toFixed(4)}</td>
        <td>${Number(m.p95_latency_ms).toFixed(2)} ms</td>
      </tr>
    `).join("");

    const ext = data.benchmark.extraction_eval || {};
    const elig = data.benchmark.eligibility_safety || {};
    benchDiv.innerHTML = `
      <table>
        <thead>
          <tr><th>Retriever</th><th>Held-Out nDCG@10</th><th>Held-Out Recall@10</th><th>MRR@10</th><th>p95 Latency</th></tr>
        </thead>
        <tbody>${rows}</tbody>
      </table>
      <div style="margin-top:8px; font-size:12px;">
        Extraction Held-Out (N=${ext.heldout_count ?? "-"}): Field Macro-F1=<strong>${ext.field_macro_f1 ?? "-"}</strong> |
        Supported Citation Rate=<strong>${elig.supported_citation_rate ?? "-"}</strong> |
        Unknown Handling Rate=<strong>${elig.unknown_handling_rate ?? "-"}</strong> |
        False Eligible Rate=<strong>${elig.false_eligible_rate ?? "-"}</strong>
      </div>
    `;
  } else {
    benchDiv.textContent = "Run scripts/benchmark.py to populate held-out retrieval & extraction benchmarks.";
  }
}

async function loadWatchlist() {
  const res = await fetch("/api/watchlist");
  const data = await res.json();
  const box = document.getElementById("watchlistContainer");
  document.getElementById("kpiWatchlist").textContent = data.count ?? 0;

  if (!data.items || data.items.length === 0) {
    box.textContent = "No watchlist items yet. Mark a tender below to add it.";
    return;
  }

  box.innerHTML = data.items.map((w) => `
    <div style="border-bottom:1px solid #e2e8f0; padding:8px 0;">
      <div><strong>${escapeHtml(w.title)}</strong></div>
      <div style="font-size:12px; color:#475569;">
        Status: <span class="badge badge-unknown">${escapeHtml(w.status)}</span>
        · Reviewer: ${escapeHtml(w.reviewer)}
        · <a href="${escapeHtml(w.source_url)}" target="_blank" rel="noopener">OCDS Source</a>
      </div>
      ${w.note ? `<div style="font-size:12px; margin-top:2px;">Note: ${escapeHtml(w.note)}</div>` : ""}
    </div>
  `).join("");
}

async function markWatchlist(canonicalId, status) {
  const payload = {
    status: status,
    reviewer: "BidOps Analyst",
    note: `Marked ${status} from TenderLens UI`,
    idempotency_key: `ui-${canonicalId}-${status}`,
  };
  await fetch(`/api/watchlist/${encodeURIComponent(canonicalId)}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  await loadWatchlist();
}

async function runSearch() {
  const req = getProfilePayload();
  const res = await fetch("/api/search", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(req),
  });
  const data = await res.json();
  document.getElementById("searchMeta").textContent =
    `Mode: ${data.mode.toUpperCase()} · Returned ${data.count} notices in ${data.latency_ms} ms`;

  const container = document.getElementById("resultsContainer");
  if (!data.results || data.results.length === 0) {
    container.innerHTML = "<p>No notices matched the active filters.</p>";
    return;
  }

  container.innerHTML = data.results.map((r) => {
    const valStr = r.value_gbp == null ? "UNKNOWN" : `GBP ${Number(r.value_gbp).toLocaleString()}`;
    const staleTag = r.is_stale_deadline ? `<span class="badge badge-stale">STALE / AWARDED</span>` : "";
    const checksHtml = r.checklist.map((c) => `
      <tr>
        <td>${escapeHtml(c.criterion)}</td>
        <td><span class="${badgeClass(c.status)}">${escapeHtml(c.status)}</span></td>
        <td>${escapeHtml(c.citation)} (<a href="${escapeHtml(c.source_url)}" target="_blank" rel="noopener">OCDS</a>)</td>
      </tr>
    `).join("");

    return `
      <div class="result-card">
        <div class="result-head">
          <div>
            <div class="result-title">#${r.rank} · ${escapeHtml(r.title)}</div>
            <div class="meta">
              <span>OCID: <code>${escapeHtml(r.canonical_id)}</code></span>
              <span>Buyer: ${escapeHtml(r.buyer_name)}</span>
              <span>Stage: ${escapeHtml(r.stage)}</span>
              <span>CPV: ${escapeHtml(r.cpv_code)}</span>
              <span>Value: ${escapeHtml(valStr)}</span>
              <span>Deadline: ${escapeHtml(r.submission_deadline)}</span>
              <span>SME: ${escapeHtml(r.sme_suitable)}</span>
            </div>
          </div>
          <div style="text-align:right; white-space:nowrap;">
            <span class="${badgeClass(r.eligibility_summary)}">${escapeHtml(r.eligibility_summary)}</span>
            ${staleTag}
            <div style="font-size:11px; color:#64748b; margin-top:4px;">Score: ${Number(r.score).toFixed(4)}</div>
          </div>
        </div>
        <table>
          <thead><tr><th>Criterion</th><th>Status</th><th>Source-Linked Citation</th></tr></thead>
          <tbody>${checksHtml}</tbody>
        </table>
        <div class="actions">
          <button type="button" class="btn btn-primary btn-sm" onclick="markWatchlist('${escapeHtml(r.canonical_id)}', 'shortlisted')">Shortlist</button>
          <button type="button" class="btn btn-secondary btn-sm" onclick="markWatchlist('${escapeHtml(r.canonical_id)}', 'reviewing')">Mark Reviewing</button>
          <button type="button" class="btn btn-secondary btn-sm" onclick="markWatchlist('${escapeHtml(r.canonical_id)}', 'no_bid')">No-Bid</button>
          <a href="${escapeHtml(r.source_url)}" target="_blank" rel="noopener" style="font-size:12px; margin-left:auto;">View Official Contracts Finder Notice →</a>
        </div>
      </div>
    `;
  }).join("");
}

async function downloadExport(format) {
  const payload = { ...getProfilePayload(), format };
  const res = await fetch("/api/export", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  const text = await res.text();
  const blob = new Blob([text], { type: format === "json" ? "application/json" : "text/csv" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = `tenderlens_comparison.${format}`;
  a.click();
  URL.revokeObjectURL(url);
}

document.getElementById("searchForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  await runSearch();
});
document.getElementById("exportCsvBtn").addEventListener("click", () => downloadExport("csv"));
document.getElementById("exportJsonBtn").addEventListener("click", () => downloadExport("json"));

(async () => {
  await loadSummary();
  await loadWatchlist();
  await runSearch();
})();
