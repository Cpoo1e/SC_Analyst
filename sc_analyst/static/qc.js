"use strict";

const $ = (id) => document.getElementById(id);
const escapeHtml = (value) => String(value ?? "").replace(/[&<>"']/g, (character) => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"})[character]);
const number = (value) => value === null || value === undefined ? "—" : Number(value).toLocaleString(undefined, {maximumFractionDigits: 2});
const percent = (part, whole) => part === null || part === undefined || !whole ? "—" : number(100 * part / whole) + "%";
const empty = (text) => `<p class="empty-state">${escapeHtml(text)}</p>`;
const names = {n_genes: "Detected genes / cell", total_counts: "Counts / cell", pct_mt: "Mitochondrial %", pct_ribo: "Ribosomal %", pct_hb: "Haemoglobin %"};
const ruleNames = {min_genes: "Low detected-gene count", max_genes: "High detected-gene count", min_counts: "Low total count", max_counts: "High total count", max_pct_mt: "High mitochondrial fraction", min_cells_per_gene: "Low gene prevalence"};
const stages = {import: "Import counts", metrics: "QC metrics", plan: "Build QC rules", preview: "Filtering preview", export: "Export results"};
const runId = location.pathname.split("/").filter(Boolean).at(-1);
let run = null;
let report = null;
let checkpointKey = null;
let offset = 0;
let hasMore = false;
let busy = false;
let tableRequest = 0;
let settingsLoaded = false;
let revising = false;
let adviceBusy = false;
let adviceVersion = 0;
let adviceHistory = [];

function message(text = "") {
  $("message").textContent = text;
  $("message").hidden = !text;
}

async function api(path, body) {
  const response = await fetch(path, body === undefined ? {} : {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body)});
  const data = await response.json();
  if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail || data));
  return data;
}

function table(headers, rows) {
  if (!rows.length) return empty("No records in this category.");
  return '<div class="table-scroll"><table><thead><tr>' + headers.map((header) => `<th>${escapeHtml(header)}</th>`).join("") + "</tr></thead><tbody>" + rows.map((row) => "<tr>" + row.map((value) => `<td>${escapeHtml(value ?? "—")}</td>`).join("") + "</tr>").join("") + "</tbody></table></div>";
}

function histogram(metric, label, minimum = null, maximum = null) {
  const before = metric.before.histogram, after = metric.after?.histogram;
  const width = 420, height = 135, peak = Math.max(...before.counts, ...(after?.counts || []), 1);
  let bars = "";
  for (let index = 0; index < before.counts.length; index++) {
    const x = index * width / before.counts.length, barWidth = width / before.counts.length;
    bars += `<rect x="${x}" y="${height - before.counts[index] / peak * height}" width="${barWidth}" height="${before.counts[index] / peak * height}" fill="#dce3dc"/>`;
    if (after) bars += `<rect x="${x}" y="${height - after.counts[index] / peak * height}" width="${barWidth}" height="${after.counts[index] / peak * height}" fill="#2f805b" opacity=".85"/>`;
  }
  for (const value of [minimum, maximum]) {
    if (value === null || value === undefined) continue;
    const x = Math.max(0, Math.min(width, (value - before.edges[0]) / (before.edges.at(-1) - before.edges[0]) * width));
    bars += `<line x1="${x}" x2="${x}" y1="0" y2="${height}" stroke="#b46b26" stroke-width="2" stroke-dasharray="5 3"/>`;
  }
  const caption = `Input n=${number(metric.before.n)} · median ${number(metric.before.quantiles.median)}${metric.after ? ` | retained n=${number(metric.after.n)} · median ${number(metric.after.quantiles.median)}` : " | filtering pending"}`;
  return `<div class="chart"><h3>${escapeHtml(label)}</h3><svg viewBox="-3 -4 426 143" role="img" aria-label="${escapeHtml(label)} before and after histogram">${bars}</svg><div class="axis"><span>${number(before.edges[0])}</span><span>${number(before.edges.at(-1))}</span></div><p class="chart-caption">${caption}<br>Y-axis: observations per bin, peak ${number(peak)}. Shared bins; counts are not normalised.</p></div>`;
}

function renderRun() {
  $("run-title").textContent = `${run.request.input_path} · run ${run.id.slice(0, 8)}` + (run.parent_id ? ` · revision of ${run.parent_id.slice(0, 8)}` : "");
  $("status").textContent = run.status.replaceAll("_", " ");
  $("edit-run").href = $("revise-run").href = `/?run=${run.id}`;
  $("stages").innerHTML = Object.entries(stages).map(([key, label]) => `<div class="stage ${run.completed.includes(key) ? "done" : run.stage === key ? "running" : ""}">${run.completed.includes(key) ? "✓ " : ""}${label}</div>`).join("");
  const review = run.decision?.requires_review && run.completed.includes("plan") && !run.completed.includes("preview");
  const noFilters = run.resolved_thresholds && run.resolved_thresholds.min_cells === null && Object.values(run.resolved_thresholds.samples).every((bounds) => Object.values(bounds).every((value) => value === null));
  const checkpoint = noFilters ? "No QC filters will be applied. Continuing retains every input cell and gene. Set rules below and preview a revision to change the policy." : review ? "The QC policy needs review. Check its recorded warnings or legacy questions below. A revision uses your selected rules." : run.completed.includes("preview") ? "Filtering preview is ready. Review the retained cells and genes, then export." : run.completed.includes("metrics") ? "Metrics are ready. Set filtering rules below and preview a revision, or continue with the saved settings." : "Import and metric calculations must complete before QC diagnostics are available.";
  const started = run.events.filter((event) => event.event === "started" && event.stage === run.stage).at(-1);
  const elapsed = started ? ` · ${Math.floor((Date.now() - Date.parse(started.at)) / 1000)} seconds` : "";
  $("progress-detail").textContent = run.error || (run.status === "paused" ? checkpoint : run.status === "pause_requested" ? "Pause requested: finishing the current stage and saving a checkpoint." : run.status === "completed" ? noFilters ? "QC assessment complete. No filters were applied; the exported counts are unchanged." : "QC complete. Filtered counts and reports are available below." : run.stage ? `${stages[run.stage]}${elapsed}` : run.status);
  $("resume").textContent = run.status === "failed" ? "Retry from checkpoint" : noFilters ? run.completed.includes("preview") ? "Export unchanged counts" : "Continue without filtering" : review ? "Continue with saved policy" : run.completed.includes("preview") ? "Export filtered counts" : run.completed.includes("metrics") ? "Continue to threshold decisions" : "Resume saved settings";
  const needsRevision = !run.qc_engine_version && !run.completed.includes("plan");
  $("resume").disabled = needsRevision || !["paused", "failed"].includes(run.status);
  if (needsRevision) {
    $("resume").textContent = "Create revision to choose filters";
    $("progress-detail").textContent = "This legacy run predates the current QC engine. Review the explicit rules below and preview a revision; old Auto settings are not carried forward.";
  }
  if (run.preview?.empty_result) {
    $("resume").disabled = true;
    $("resume").textContent = "Revise filters before exporting";
    $("progress-detail").textContent = "These filters leave no cells or genes. Adjust the rules below and preview a revision.";
  }
  if (!settingsLoaded) { fillThresholdSettings(run.request); settingsLoaded = true; }
  $("preview-settings").disabled = revising || !run.completed.includes("metrics") || ["running", "pause_requested", "cancelling"].includes(run.status);
  $("ask-advice").disabled = adviceBusy || !run.completed.includes("metrics") || !$("advice-model").value;
  $("load-advice-models").disabled = adviceBusy;
  $("advice-model").disabled = adviceBusy;
  $("clear-advice").disabled = adviceBusy;
  $("pause").disabled = run.status !== "running";
  $("cancel").disabled = !["running", "pause_requested"].includes(run.status);
  updateRecordControls();
  $("explanation").textContent = run.decision?.explanation || "Choose explicit values, adaptive per-sample rules or no filtering. QC does not require a model.";
  $("methodology").textContent = run.decision?.methodology || "Cell rules use input metrics, followed by the optional gene-prevalence filter across retained cells. Preview the measured effect before exporting.";
  $("dataset-context").textContent = JSON.stringify(run.request.dataset_context || {}, null, 2);
  $("evidence-trace").textContent = JSON.stringify((run.decision?.attempts || []).filter((attempt) => attempt.tool_result || attempt.candidate_preview).map(({action, arguments: args, tool_result, candidate_preview}) => ({action: action || "preview_candidate_policy", arguments: args || {}, result: tool_result || candidate_preview})), null, 2);
  $("legacy-evidence").hidden = !run.decision?.attempts?.length;
  $("information-requests").replaceChildren();
  for (const question of [...(run.decision?.warnings || []), ...(run.decision?.information_requests || [])]) {
    const item = document.createElement("p"); item.className = "warning"; item.textContent = question; $("information-requests").append(item);
  }
  if (review && (run.decision.rationales || []).some((item) => ["investigate", "insufficient_evidence"].includes(item.method) && !(item.missing_information || []).length)) {
    const item = document.createElement("p"); item.className = "warning"; item.textContent = "This saved policy requested investigation without a specific next step. Create a revision to replan; continuing will not resolve that investigation."; $("information-requests").append(item);
  }
  $("script").textContent = run.code || "Filtering code has not been generated yet.";
  $("model-details").textContent = run.decision?.engine ? `QC engine: ${run.decision.engine} · template: ${run.decision.template_version} · no model inference` : run.decision?.model ? `Legacy local-model policy: ${run.decision.model.name} · template: ${run.decision.template_version}` : "Curated QC rules; optional advice is separate from analysis.";
  $("files").replaceChildren();
  for (const artifact of run.artifacts) {
    const link = document.createElement("a");
    link.href = `/api/runs/${run.id}/artifacts/${artifact.split("/").map(encodeURIComponent).join("/")}`;
    link.textContent = artifact;
    link.download = artifact.split("/").at(-1);
    $("files").append(link);
  }
  const {metrics, preview, decision, code, resolved_thresholds, artifacts, ...manifest} = run;
  $("manifest").textContent = JSON.stringify(manifest, null, 2);
}

function renderDistributions() {
  if (!report) return;
  const sample = $("sample-select").value, data = report.samples[sample];
  if (!data) return;
  const thresholds = run.resolved_thresholds?.samples[sample] || {};
  const available = (key) => report.metric_availability?.[key] ?? (key !== "pct_mt" || report.mt_available);
  $("after-basis").textContent = report.after_basis + ". Thresholds are evaluated on input cell metrics; after-gene-filter metrics can cross these lines without triggering another filtering pass.";
  $("metric-charts").innerHTML = Object.entries(data.metrics).map(([key, metric]) => !available(key) ? empty(`${names[key]} is unavailable: no matching gene symbols were identified. Stored zeros do not establish biological absence.`) : histogram(metric, names[key], key === "n_genes" ? thresholds.min_genes : key === "total_counts" ? thresholds.min_counts : null, key === "n_genes" ? thresholds.max_genes : key === "total_counts" ? thresholds.max_counts : key === "pct_mt" ? thresholds.max_pct_mt : null)).join("");
  $("metric-summary").innerHTML = table(["Metric", "Input median", "Input IQR", "Retained median", "Retained IQR"], Object.entries(data.metrics).filter(([key]) => available(key)).map(([key, metric]) => [names[key], number(metric.before.quantiles.median), metric.before.quantiles.q25 === undefined ? "—" : `${number(metric.before.quantiles.q25)}–${number(metric.before.quantiles.q75)}`, number(metric.after?.quantiles.median), metric.after?.quantiles.q25 === undefined ? "—" : `${number(metric.after.quantiles.q25)}–${number(metric.after.quantiles.q75)}`]));
}

function renderDiagnostics() {
  const density = report.complexity_density;
  const peak = Math.max(...density.counts.flat(), 1);
  let bins = "";
  for (let x = 0; x < density.counts.length; x++) for (let y = 0; y < density.counts[x].length; y++) {
    const count = density.counts[x][y];
    if (count) bins += `<rect x="${x * 12}" y="${(31 - y) * 6}" width="12" height="6" fill="#246b53" opacity="${.12 + .88 * Math.log1p(count) / Math.log1p(peak)}"><title>${number(count)} cells</title></rect>`;
  }
  $("complexity").innerHTML = `<svg viewBox="-2 -2 388 196" role="img" aria-label="All input cells, counts versus genes density">${bins}</svg><p class="chart-caption">All samples · x ${number(density.xedges[0])}–${number(density.xedges.at(-1))} · y ${number(density.yedges[0])}–${number(density.yedges.at(-1))} · peak bin ${number(peak)} cells</p>`;
  const ranked = report.ranked_counts;
  const maxX = Math.max(1, Math.log10(ranked.total_cells)), maxY = Math.max(1, ...ranked.counts.map((count) => Math.log10(count + 1)));
  const points = ranked.rank.map((rank, index) => `${Math.log10(rank) / maxX * 384},${192 - Math.log10(ranked.counts[index] + 1) / maxY * 192}`).join(" ");
  $("ranked-counts").innerHTML = `<svg viewBox="-3 -3 390 198" role="img" aria-label="Ranked counts across all input cells"><polyline points="${points}" fill="none" stroke="#246b53" stroke-width="2"/></svg><p class="chart-caption">All samples · rank 1–${number(ranked.total_cells)} · log10(counts + 1) 0–${number(maxY)}</p>`;
}

function renderDecisions() {
  const rules = report.thresholds || [];
  if (!rules.length) {
    $("thresholds-report").innerHTML = empty("Thresholds have not been resolved yet. If paused after metrics, continue to threshold decisions above.");
    $("reason-summary").innerHTML = empty("Cell exclusion counts will appear after the filtering preview.");
    return;
  }
  const cards = rules.map((rule) => {
    const threshold = rule.value === null ? "no filter" : `${escapeHtml(rule.operator)} ${number(rule.value)} ${escapeHtml(rule.unit || "")} triggers exclusion`;
    const impact = rule.parameter === "min_cells_per_gene" ? `<span>Genes removed: ${number(rule.failed_genes)}</span>` : `<span>Input median: ${number(rule.input_median)}</span><span>Fails: ${number(rule.failed_cells)} (${percent(rule.failed_cells, rule.sample_cells)})</span><span>Fails only this rule: ${number(rule.unique_failures)}</span>`;
    const evidence = (rule.evidence || []).length ? '<details><summary>Measured evidence</summary>' + table(["Reference", "Sample", "Metric", "Statistic", "Value", "Unit", "Population"], rule.evidence.map((fact) => [fact.id, fact.sample, fact.metric, fact.statistic, number(fact.value), fact.unit, fact.population])) + "</details>" : "";
    const percentile = rule.percentile === null || rule.percentile === undefined ? "" : `<p class="hint">Verified percentile: ${number(rule.percentile)}</p>`;
    const missing = (rule.missing_information || []).length ? `<p class="hint">Information that would help: ${escapeHtml(rule.missing_information.join("; "))}</p>` : "";
    return `<article class="threshold-decision"><h3>${escapeHtml(rule.sample)} · ${escapeHtml(rule.label)}</h3><div class="source">${escapeHtml(rule.source)} · ${escapeHtml(rule.method || "not recorded")} · ${escapeHtml(rule.parameter)} ${threshold}</div><p>${escapeHtml(rule.rationale)}</p><div class="evidence">${impact}</div>${percentile}${evidence}${missing}</article>`;
  });
  $("thresholds-report").innerHTML = '<div class="threshold-cards">' + cards.join("") + "</div>";
  $("reason-summary").innerHTML = report.filtered ? table(["Sample", "Criterion", "Cells failing", "% of sample", "Only this criterion"], rules.filter((rule) => rule.parameter !== "min_cells_per_gene").map((rule) => [rule.sample, rule.label, number(rule.failed_cells), percent(rule.failed_cells, rule.sample_cells), number(rule.unique_failures)])) : empty("Exclusion counts become available after previewing filters.");
}

function renderReport() {
  $("warnings").innerHTML = (run.metrics?.warnings || []).map((warning) => `<p class="warning">${escapeHtml(warning)}</p>`).join("");
  if (!run.qc_engine_version) $("warnings").innerHTML += '<p class="warning">Legacy run: any recorded model explanations are unverified. Review all filtering modes when creating a revision; unset Auto choices become Off.</p>';
  if (!report) {
    $("stats").innerHTML = empty("No metrics checkpoint yet. This page will update as the analysis progresses.");
    for (const id of ["thresholds-report", "metric-charts", "reason-summary", "gene-groups", "annotation-summary", "coverage"]) $(id).innerHTML = empty("Available after the corresponding QC checkpoint.");
    return;
  }
  $("warnings").innerHTML += (report.flags || []).map((warning) => `<p class="warning">${escapeHtml(warning)}</p>`).join("");
  const totals = report.totals;
  $("report-phase").textContent = report.filtered ? "Filtering preview available" : "Input metrics · filtering pending";
  const stats = [[totals.cells_before, "Input cells"], [totals.cells_retained, "Retained cells"], [totals.cells_retained === null ? null : totals.cells_before - totals.cells_retained, "Removed cells"], [totals.genes_before, "Input genes"], [totals.genes_retained, "Retained genes"], [totals.genes_retained === null ? null : totals.genes_before - totals.genes_retained, "Removed genes"]];
  $("stats").innerHTML = stats.map(([value, label]) => `<div class="stat"><strong>${number(value)}</strong><span>${label}</span></div>`).join("");
  $("retention").innerHTML = report.filtered ? `<p class="hint">Cells retained: ${percent(totals.cells_retained, totals.cells_before)} · genes retained: ${percent(totals.genes_retained, totals.genes_before)} · input counts retained in final matrix: ${percent(totals.final_counts, totals.input_counts)}</p><div class="retention-track"><svg viewBox="0 0 100 13" preserveAspectRatio="none" role="img" aria-label="${percent(totals.cells_retained, totals.cells_before)} of cells retained"><rect width="${100 * totals.cells_retained / Math.max(1, totals.cells_before)}" height="13" fill="#2f805b"/></svg></div>` : empty("Filtering has not run yet. These are input metrics, not the completed QC result.");
  if (run.preview?.empty_result) $("retention").innerHTML += '<p class="warning">These thresholds leave no cells or genes. Edit thresholds and create a revision before export.</p>';
  $("sample-summary").innerHTML = table(["Sample", "Input cells", "Retained", "Removed", "% retained", "Input counts", "Final counts"], Object.entries(report.samples).map(([sample, data]) => [sample, number(data.before), number(data.retained), number(data.removed), percent(data.retained, data.before), number(data.input_counts), number(data.final_counts)]));
  const previousSample = $("sample-select").value;
  $("sample-select").replaceChildren();
  $("record-sample").replaceChildren(new Option("All samples", ""));
  for (const sample of Object.keys(report.samples)) {
    $("sample-select").add(new Option(sample, sample));
    $("record-sample").add(new Option(sample, sample));
  }
  if (Object.hasOwn(report.samples, previousSample)) $("sample-select").value = previousSample;
  renderDistributions();
  renderDiagnostics();
  renderDecisions();
  $("reason-combinations").innerHTML = report.filtered ? table(["Failed criteria (exact combination)", "Removed cells"], report.reason_combinations.map((item) => [item.reasons.split(";").map((key) => ruleNames[key] || key).join(" + "), number(item.cells)])) : empty("Filtering has not run yet.");
  $("gene-groups").innerHTML = table(["Symbol group", "Input genes", "Retained genes", "Removed genes", "Input counts", "% input counts", "Final counts"], report.gene_categories.map((group) => [group.label, number(group.before), number(group.retained), number(group.removed), number(group.input_counts), percent(group.input_counts, totals.input_counts), number(group.final_counts)]));
  $("gene-prevalence").innerHTML = histogram(report.gene_prevalence, "Cells detecting each gene");
  $("removed-genes").innerHTML = report.filtered ? table(["Gene ID", "Symbol", "Input counts", "Detecting cells before", "After cell filtering"], report.top_removed_genes.map((gene) => [gene.gene_id, gene.symbol, number(gene.input_counts), number(gene.cells_before), number(gene.cells_after_cell_filter)])) : empty("Removed genes will be listed after the filtering preview.");
  $("abundant-genes").innerHTML = table(["Gene ID", "Symbol", "Input counts", "% of all input counts"], report.top_expressed_genes.map((gene) => [gene.gene_id, gene.symbol, number(gene.counts), number(gene.fraction_pct) + "%"]));
  $("annotation-summary").innerHTML = report.annotations.length ? table(["Metadata column", "Sample", "Supplied label", "Input cells", "Retained", "Removed", "% retained"], report.annotations.map((item) => [item.column, item.sample, item.label, number(item.before), number(item.retained), number(item.removed), percent(item.retained, item.before)])) : empty("No supported cell-type annotations were supplied. Supply a cell_type, celltype, cell_type_annotation or annotation column in cell metadata to inspect removal by existing labels. No identities are inferred.");
  $("coverage").innerHTML = table(["Assessment", "Status"], [["Raw-count and identifier validation", "Performed at import; integer-like values cannot prove biological rawness"], ["Zero-count input cells", number(totals.zero_count_cells)], ["Unexpressed input genes", number(totals.unexpressed_genes)], ["Counts removed with cells", number(totals.counts_removed_with_cells)], ["Counts removed with gene filtering", number(totals.counts_removed_with_genes)], ["Mitochondrial symbol matching", `${run.metrics.mt_genes} matching genes · prefix ${run.request.mt_prefix || "disabled"}`], ["Ribosomal pattern", "Whole uppercase symbols: RPS/RPL + digits + optional single-letter suffix; RPLP0–2; RPSA. Not exhaustive."], ["Haemoglobin pattern", "Explicit human/mouse symbol list; not exhaustive. See exact matching rules below."], ["Doublet detection", "Not assessed"], ["Ambient RNA correction", "Not assessed"], ["Empty-droplet calling", "Not assessed; use already cell-called counts where appropriate"], ["Biological cell-type inference", "Not assessed"], ["Optional local advice", "Read-only interpretation; does not change this analysis"]]);
  $("report-notes").replaceChildren();
  $("gene-rules").textContent = JSON.stringify(report.gene_group_rules || {}, null, 2);
  for (const note of report.notes) { const item = document.createElement("li"); item.textContent = note; $("report-notes").append(item); }
}

async function loadRecords() {
  if (!run?.completed.includes("metrics")) { $("record-table").innerHTML = empty("Metrics are not ready yet."); return; }
  const request = ++tableRequest;
  const parameters = new URLSearchParams({kind: $("record-kind").value, state: $("record-state").value, sample: $("record-kind").value === "cells" ? $("record-sample").value : "", reason: $("record-reason").value, query: $("record-query").value, offset: String(offset), limit: "50"});
  $("record-position").textContent = "Loading records…";
  const data = await api(`/api/runs/${runId}/qc/table?${parameters}`);
  if (request !== tableRequest) return;
  hasMore = data.has_more;
  $("record-table").innerHTML = table(data.columns, data.rows.map((row) => data.columns.map((column) => row[column])));
  $("record-position").textContent = data.rows.length ? `Records ${offset + 1}–${offset + data.rows.length}` : "No matching records";
  $("previous-records").disabled = offset === 0;
  $("next-records").disabled = !hasMore;
}

function updateRecordControls() {
  const genes = $("record-kind").value === "genes";
  const preview = run?.completed.includes("preview");
  $("record-sample").disabled = genes;
  for (const option of $("record-state").options) option.disabled = option.value !== "all" && !preview;
  if (!preview) $("record-state").value = "all";
  for (const option of $("record-reason").options) option.disabled = Boolean(option.value) && (!preview || (genes ? option.value !== "min_cells_per_gene" : option.value === "min_cells_per_gene"));
  if ($("record-reason").selectedOptions[0]?.disabled) $("record-reason").value = "";
}

async function refresh() {
  if (busy) return;
  busy = true;
  try {
    run = await api(`/api/runs/${runId}`);
    renderRun();
    const key = run.completed.join("|");
    if (checkpointKey !== key) {
      const data = await api(`/api/runs/${runId}/qc`);
      run = data.run;
      report = data.report;
      checkpointKey = run.completed.join("|");
      renderRun();
      renderReport();
      offset = 0;
      await loadRecords();
    }
  } catch (error) { message(error.message); }
  finally { busy = false; }
}

for (const action of ["pause", "resume", "cancel"]) $(action).addEventListener("click", async () => {
  try { message(); await api(`/api/runs/${runId}/${action}`, {}); await refresh(); }
  catch (error) { message(error.message); }
});
$("sample-select").addEventListener("change", () => { renderDistributions(); clearAdvice(); });
$("record-filters").addEventListener("submit", (event) => { event.preventDefault(); offset = 0; loadRecords().catch((error) => message(error.message)); });
$("previous-records").addEventListener("click", () => { offset = Math.max(0, offset - 50); loadRecords().catch((error) => message(error.message)); });
$("next-records").addEventListener("click", () => { if (hasMore) offset += 50; loadRecords().catch((error) => message(error.message)); });
$("record-kind").addEventListener("change", updateRecordControls);
function clearAdvice() {
  adviceVersion++;
  adviceHistory = [];
  $("advice-messages").replaceChildren();
  $("advice-status").textContent = "Chat cleared. New questions use the selected sample and latest saved checkpoint.";
}

$("qc-settings").addEventListener("submit", async (event) => {
  event.preventDefault();
  if (revising) return;
  revising = true;
  renderRun();
  try {
    message();
    const revision = await api(`/api/runs/${runId}/revise`, {...run.request, model: null, ...thresholdSettings(), pause_after_metrics: false, pause_after_preview: true});
    location.assign(`/qc/${revision.id}`);
  } catch (error) { message(error.message); }
  finally { revising = false; renderRun(); }
});
$("load-advice-models").addEventListener("click", async () => {
  try {
    const result = await api("/api/models");
    $("advice-model").replaceChildren(new Option("Select a model for advice", ""));
    for (const model of result.models) $("advice-model").add(new Option(model.name, model.name));
    $("advice-status").textContent = result.error || (result.models.length ? "Choose a model to enable optional chat." : "No local models installed. See README for optional adviser setup.");
  } catch (error) { $("advice-status").textContent = error.message; }
  renderRun();
});
$("advice-model").addEventListener("change", () => { clearAdvice(); renderRun(); });
$("clear-advice").addEventListener("click", clearAdvice);
$("advice-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  if (adviceBusy) return;
  const question = $("advice-question").value.trim();
  if (!question) return;
  const version = adviceVersion;
  adviceBusy = true;
  renderRun();
  $("advice-status").textContent = "Waiting for local advice. QC controls and saved results remain available.";
  const userLine = document.createElement("p");
  userLine.className = "advice-message"; userLine.textContent = "You: " + question;
  $("advice-messages").append(userLine);
  try {
    const result = await api(`/api/runs/${runId}/qc/advice`, {model: $("advice-model").value, sample: $("sample-select").value, question, history: adviceHistory.slice(-6)});
    if (version !== adviceVersion) return;
    const answer = document.createElement("p");
    answer.className = "advice-message"; answer.textContent = "Adviser: " + result.answer;
    $("advice-messages").append(answer);
    adviceHistory.push({role: "user", content: question}, {role: "assistant", content: result.answer.slice(0, 6000)});
    adviceHistory = adviceHistory.slice(-6);
    $("advice-question").value = "";
    $("advice-status").textContent = `${result.model.name} · sample ${result.sample} · ${result.checkpoint} checkpoint. Advice has not changed any settings.`;
  } catch (error) { if (version === adviceVersion) $("advice-status").textContent = error.message; }
  finally { adviceBusy = false; renderRun(); }
});
renderThresholdControls();
refresh();
setInterval(() => { if (!document.hidden) refresh(); }, 2500);
