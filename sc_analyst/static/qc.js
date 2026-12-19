"use strict";

const $ = (id) => document.getElementById(id);
const escapeHtml = (value) => String(value ?? "").replace(/[&<>"']/g, (character) => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"})[character]);
const number = (value) => value === null || value === undefined ? "—" : Number(value).toLocaleString(undefined, {maximumFractionDigits: 2});
const percent = (part, whole) => part === null || part === undefined || !whole ? "—" : number(100 * part / whole) + "%";
const empty = (text) => `<p class="empty-state">${escapeHtml(text)}</p>`;
const names = {n_genes: "Detected genes / cell", total_counts: "Counts / cell", pct_mt: "Mitochondrial %", pct_ribo: "Ribosomal %", pct_hb: "Haemoglobin %"};
const stages = {import: "Import counts", metrics: "QC metrics", doublets: "Doublet scoring", plan: "Build QC rules", preview: "Filtering preview", export: "Export results"};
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
let selectedGene = null;
let currentGeneProfile = null;
let geneRequest = 0;
let geneSearchRequest = 0;
let geneSearchTimer = null;
let genesReady = false;
let pinnedGenes = [];
const pinsKey = "sc_analyst_genes_" + runId;
try {
  const saved = JSON.parse((window.scAnalyst || localStorage).getItem(pinsKey) || "[]");
  if (Array.isArray(saved)) pinnedGenes = [...new Map(saved.filter((gene) => gene && typeof gene.id === "string" && typeof gene.symbol === "string").map((gene) => [gene.id, gene])).values()].slice(0, 12);
} catch (_) { pinnedGenes = []; }

function message(text = "") {
  $("message").textContent = text;
  $("message").hidden = !text;
}

function table(headers, rows) {
  if (!rows.length) return empty("No records in this category.");
  return '<div class="table-scroll"><table><thead><tr>' + headers.map((header) => `<th>${escapeHtml(header)}</th>`).join("") + "</tr></thead><tbody>" + rows.map((row) => "<tr>" + row.map((value) => `<td>${value && typeof value === "object" && value.gene ? `<button class="gene-link" type="button" data-gene-id="${escapeHtml(value.gene)}">${escapeHtml(value.text || value.gene)}</button>` : escapeHtml(value ?? "—")}</td>`).join("") + "</tr>").join("") + "</tbody></table></div>";
}

function mountHistogram(container, metric, label, minimum = null, maximum = null, options = {}) {
  const before = metric.before.histogram, after = metric.after?.histogram;
  const series = [{name: "All input", counts: before.counts, color: "#c6d0d8"}];
  if (after) series.push({name: options.afterName || "Retained", counts: after.counts, color: "#559896"});
  const peak = Math.max(...before.counts, ...(after?.counts || []), 1);
  QCPlots.mount(container, {type: "histogram", title: label, edges: before.edges, series, menuControls: options.menuControls,
    x: [Math.max(0, before.edges[0]), before.edges.at(-1)], y: [0, peak * 1.06],
    xLabel: options.xLabel || label, yLabel: options.yLabel || "Cells",
    limits: [{label: "Min", value: minimum}, {label: "Max", value: maximum}], rangeFormat: options.rangeFormat,
    caption: options.caption || `Input n=${number(metric.before.n)} · median ${number(metric.before.quantiles.median)}${metric.after ? ` | ${options.afterName || "Retained"} n=${number(metric.after.n)} · median ${number(metric.after.quantiles.median)}` : " | filtering pending"}`});
}

function renderRun() {
  QCConsole.selectRun(run);
  ProjectHistory.update(run);
  $("run-title").textContent = `${run.name || (run.request.inputs?.length ? inputLabel(run.request) : run.request.input_path)} · run ${run.id.slice(0, 8)}` + (run.parent_id ? ` · revision of ${run.parent_id.slice(0, 8)}` : "");
  $("manage-current-run").disabled = false;
  $("status").textContent = run.status.replaceAll("_", " ");
  $("status").dataset.status = run.status;
  $("gene-query").disabled = $("gene-search-button").disabled = !run.completed.includes("metrics");
  $("revise-run").href = `/?run=${run.id}`;
  $("stages").innerHTML = Object.entries(stages).filter(([key]) => key !== "doublets" || run.request.doublets?.mode && run.request.doublets.mode !== "off").map(([key, label]) => `<div class="stage ${run.completed.includes(key) ? "done" : run.stage === key ? "running" : ""}">${run.completed.includes(key) ? "✓ " : ""}${label}</div>`).join("");
  const review = run.decision?.requires_review && run.completed.includes("plan") && !run.completed.includes("preview");
  const noFilters = run.request.doublets?.mode !== "remove" && run.resolved_thresholds && run.resolved_thresholds.min_cells === null && Object.values(run.resolved_thresholds.samples).every((bounds) => Object.values(bounds).every((value) => value === null));
  const checkpoint = noFilters ? "No QC filters will be applied. Continuing retains every input cell and gene. Set rules below and preview a revision to change the policy." : review ? "The QC policy needs review. Check its recorded warnings or legacy questions below. A revision uses your selected rules." : run.completed.includes("preview") ? "Filtering preview is ready. Review the retained cells and genes, then export." : run.completed.includes("metrics") ? "Metrics are ready. Set filtering rules below and preview a revision, or continue with the saved settings." : "Import and metric calculations must complete before QC diagnostics are available.";
  const started = run.events.filter((event) => event.event === "started" && event.stage === run.stage).at(-1);
  const elapsed = started ? ` · ${Math.floor((Date.now() - Date.parse(started.at)) / 1000)} seconds` : "";
  $("progress-detail").textContent = run.error || (run.status === "paused" ? checkpoint : run.status === "pause_requested" ? "Pause requested: finishing the current stage and saving a checkpoint." : run.status === "completed" ? noFilters ? "QC assessment complete. No filters were applied; the exported counts are unchanged." : "QC complete. Filtered counts and reports are available below." : run.stage ? `${stages[run.stage]}${elapsed}` : run.status);
  if (run.status === "paused" && run.completed.includes("doublets") && !run.completed.includes("plan")) $("progress-detail").textContent = run.pause_reason || "Doublet scoring complete. Review scores, thresholds and unassessed cells below before continuing.";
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
  $("ask-advice").disabled = adviceBusy || !run.completed.includes("metrics") || !$("advice-model").value || !$("sample-select").value;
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
  $("technical-files").replaceChildren();
  const downloads = {"export/filtered_counts.h5ad": "Filtered count matrix (.h5ad)", "export/report.html": "QC report (.html)",
    "export/provenance.json": "Analysis provenance (.json)", "preview/cells.tsv": "Cell metrics (.tsv)", "preview/genes.tsv": "Gene metrics (.tsv)"};
  for (const artifact of run.artifacts) {
    const link = document.createElement("a");
    link.href = `/api/runs/${run.id}/artifacts/${artifact.split("/").map(encodeURIComponent).join("/")}`;
    link.textContent = downloads[artifact] || artifact;
    if (run.snapshot_format === 1 && artifact === "export/filtered_counts.h5ad") {
      link.textContent += " · generated on download";
    }
    link.download = artifact.split("/").at(-1);
    $(downloads[artifact] ? "files" : "technical-files").append(link);
  }
  const {metrics, preview, decision, code, resolved_thresholds, artifacts, ...manifest} = run;
  QCWorkspace.update(run, report);
  QCReview.updateRun(run);
  $("manifest").textContent = JSON.stringify(manifest, null, 2);
}

function renderDistributions(draft = null, draftThresholds = null) {
  if (!report) return;
  const sample = $("sample-select").value, data = draft ? {metrics: draft} : sample ? report.samples[sample] : report.combined;
  $("stats-basis").textContent = draft ? "Draft cell filters · original metrics before gene filtering." : "Saved checkpoint statistics for the selected sample.";
  if (!data) {
    $("metric-charts").innerHTML = empty("Combined distributions are not recorded in this older checkpoint. Create a revision to save them.");
    $("metric-summary").replaceChildren();
    $("after-basis").textContent = "All samples combined · saved distributions unavailable.";
    return;
  }
  const savedBounds = draftThresholds || run.resolved_thresholds?.samples || {};
  const thresholds = sample ? savedBounds[sample] || {} : QCPlots.commonThresholds(savedBounds);
  const available = (key) => report.metric_availability?.[key] ?? (key !== "pct_mt" || report.mt_available);
  $("after-basis").textContent = (sample || "All samples combined") + " · " + report.after_basis + ". Thresholds are evaluated on input metrics; retained metrics are not filtered again." + (!sample ? " Shared limits may have sample exceptions; inspect resolved thresholds on Samples." : "");
  $("metric-charts").replaceChildren();
  if (draft) $("after-basis").textContent = (sample || "All samples combined") + " · Draft cell filters on original metrics, before gene filtering. Overview shows saved results.";
  for (const [key, metric] of Object.entries(data.metrics)) {
    const holder = document.createElement("div"); $("metric-charts").append(holder);
    if (!available(key)) holder.innerHTML = empty(`${names[key]} is unavailable: no matching gene symbols were identified. Stored zeros do not establish biological absence.`);
    else mountHistogram(holder, metric, names[key], key === "n_genes" ? thresholds.min_genes : key === "total_counts" ? thresholds.min_counts : null, key === "n_genes" ? thresholds.max_genes : key === "total_counts" ? thresholds.max_counts : key === "pct_mt" ? thresholds.max_pct_mt : null, {afterName: draft ? "Draft retained" : "Retained"});
  }
  $("metric-summary").innerHTML = table(["Metric", "Input median", "Input IQR", "Retained median", "Retained IQR"], Object.entries(data.metrics).filter(([key]) => available(key)).map(([key, metric]) => [names[key], number(metric.before.quantiles.median), metric.before.quantiles.q25 === undefined ? "—" : `${number(metric.before.quantiles.q25)}–${number(metric.before.quantiles.q75)}`, number(metric.after?.quantiles.median), metric.after?.quantiles.q25 === undefined ? "—" : `${number(metric.after.quantiles.q25)}–${number(metric.after.quantiles.q75)}`]));
}

function renderDiagnostics() {
  const density = report.complexity_density;
  QCPlots.mount($("complexity"), {type: "density", title: "Counts vs detected genes", x: [Math.max(0, density.xedges[0]), density.xedges.at(-1)], y: [Math.max(0, density.yedges[0]), density.yedges.at(-1)], counts: density.counts, values: density.counts, xedges: density.xedges, yedges: density.yedges, xLabel: "log10(input counts + 1)", yLabel: "log10(detected genes + 1)", valueLabel: "Cells per tile", caption: "All samples · every input cell contributes to a tile. Density is descriptive and does not classify doublets."});
  const ranked = report.ranked_counts;
  const points = ranked.rank.map((rank, index) => ({x: Math.log10(rank), y: Math.log10(ranked.counts[index] + 1), label: `Cell rank: ${number(rank)}\nInput counts: ${number(ranked.counts[index])}`}));
  QCPlots.mount($("ranked-counts"), {type: "line", title: "Ranked input cell counts", points, x: [0, Math.max(1, Math.log10(ranked.total_cells))], y: [0, Math.max(1, ...points.map((point) => point.y))], xLabel: "Cell rank · log scale", yLabel: "Input counts · log scale", xFormat: (value) => number(10 ** value), yFormat: (value) => number(10 ** value - 1), caption: `All samples · ${number(ranked.total_cells)} cells. Up to 256 rank positions are displayed from the complete ranking; analysis uses all cells. Empty-droplet calling is not performed.`});
}

function geneError(error) {
  $("gene-status").textContent = error.message;
  $("gene-status").className = "warning";
}

function renderPins() {
  $("pinned-genes").replaceChildren();
  for (const gene of pinnedGenes) {
    const chip = document.createElement("span"); chip.className = "gene-chip";
    const select = document.createElement("button"); select.type = "button"; select.textContent = gene.symbol || gene.id; select.title = gene.id;
    select.setAttribute("aria-label", "Inspect pinned gene " + (gene.symbol || gene.id) + ", " + gene.id);
    select.addEventListener("click", () => selectGene(gene).catch(geneError));
    const remove = document.createElement("button"); remove.type = "button"; remove.textContent = "×"; remove.setAttribute("aria-label", "Unpin " + gene.id);
    remove.addEventListener("click", () => { pinnedGenes = pinnedGenes.filter((item) => item.id !== gene.id); savePins(); });
    chip.append(select, remove); $("pinned-genes").append(chip);
  }
  const pinned = selectedGene && pinnedGenes.some((gene) => gene.id === selectedGene.id);
  $("pin-gene").textContent = pinned ? "Unpin gene" : pinnedGenes.length >= 12 ? "Pin shelf full (12)" : "Pin gene";
  $("pin-gene").disabled = !selectedGene || (!pinned && pinnedGenes.length >= 12);
}

function savePins() {
  try { (window.scAnalyst || localStorage).setItem(pinsKey, JSON.stringify(pinnedGenes)); }
  catch (_) { $("gene-status").textContent = "Pins are kept for this page only because browser storage is unavailable."; }
  renderPins();
}

async function searchGenes() {
  if (!run?.completed.includes("metrics")) return;
  const request = ++geneSearchRequest;
  const query = $("gene-query").value.trim();
  let result;
  try { result = await api(`/api/runs/${runId}/qc/genes?${new URLSearchParams({query, limit: "12"})}`); }
  catch (error) { if (request === geneSearchRequest) throw error; return; }
  if (request !== geneSearchRequest) return;
  if (query) $("gene-suggestions").open = true;
  $("gene-results").replaceChildren();
  for (const gene of result.genes) {
    const button = document.createElement("button"); button.type = "button"; button.className = "gene-result"; button.dataset.geneId = gene.id;
    button.setAttribute("aria-pressed", String(selectedGene?.id === gene.id));
    const name = document.createElement("strong"); name.textContent = gene.symbol || gene.id;
    const detail = document.createElement("small"); detail.textContent = `${gene.id} · ${number(gene.input_counts)} counts · ${number(gene.input_detected_cells)} cells`;
    button.append(name, detail); button.addEventListener("click", () => selectGene(gene).catch(geneError)); $("gene-results").append(button);
  }
  if (!result.genes.length) $("gene-results").innerHTML = empty("No matching gene IDs or symbols. Try part of an identifier.");
  $("gene-search-note").textContent = result.basis + " Search is literal; suggestions are ranked by total counts.";
}

async function selectGene(gene, scroll = false) {
  $("gene-suggestions").open = false;
  selectedGene = {id: gene.id, symbol: gene.symbol || gene.id};
  QCWorkspace.selectGene(selectedGene);
  for (const button of $("gene-results").querySelectorAll("button[data-gene-id]")) button.setAttribute("aria-pressed", String(button.dataset.geneId === gene.id));
  renderPins();
  await loadGeneProfile();
  if (scroll) $("gene-inspector").scrollIntoView({block: "start"});
}

async function loadGeneProfile() {
  if (!selectedGene || !run?.completed.includes("metrics")) return;
  const request = ++geneRequest;
  $("gene-status").className = "hint"; $("gene-status").textContent = "Reading saved counts for " + selectedGene.id + "…";
  $("gene-profile").hidden = true;
  let result;
  try { result = await api(`/api/runs/${runId}/qc/gene?${new URLSearchParams({gene_id: selectedGene.id, sample: $("sample-select").value, state: $("gene-state").value})}`); }
  catch (error) { if (request === geneRequest) throw error; return; }
  if (request !== geneRequest) return;
  currentGeneProfile = result;
  selectedGene = {id: result.gene.id, symbol: result.gene.symbol};
  $("gene-status").textContent = "Saved input expression · changing this view does not change filtering.";
  renderGeneProfile(); renderPins();
}

function renderGeneProfile(keepView = false) {
  const profile = currentGeneProfile;
  if (!profile) return;
  $("gene-profile").hidden = false;
  $("gene-title").textContent = `${profile.gene.symbol} · ${profile.gene.id}`;
  const population = profile.state === "all" ? "All input cells" : profile.state === "retained" ? "Retained cells" : "Removed cells";
  $("gene-sample-name").textContent = `${profile.sample} · ${population} · ${number(profile.summary.view_cells)} / ${number(profile.summary.sample_input_cells)} sample cells · ${profile.stage} checkpoint`;
  $("gene-warning").hidden = profile.gene.retained_in_export !== false;
  $("gene-warning").textContent = "The current filters exclude this gene from export. These plots show its original input expression for inspection.";
  const summary = profile.summary;
  const stats = [[number(summary.view_cells), "Cells in this view"], [percent(summary.detected_cells, summary.view_cells), `${number(summary.detected_cells)} expressing cells`], [number(summary.mean_raw_counts), "Mean raw counts / cell"], [number(summary.total_raw_counts), "Total raw gene counts"]];
  $("gene-stats").innerHTML = stats.map(([value, label]) => `<div class="stat"><strong>${escapeHtml(value)}</strong><span>${escapeHtml(label)}</span></div>`).join("");
  const density = profile.density, mode = $("gene-color").value;
  const valueLabel = mode === "counts" ? "Cells per tile" : mode === "detection_percent" ? "Expressing cells (%)" : "Mean raw counts / cell";
  QCPlots.mount($("gene-map"), {type: "density", title: `${profile.gene.symbol} · ${profile.gene.id} QC map`, keepView, x: [density.xedges[0], density.xedges.at(-1)], y: [density.yedges[0], density.yedges.at(-1)], xedges: density.xedges, yedges: density.yedges, counts: density.counts, values: density[mode], linearColor: mode === "detection_percent", colorMax: mode === "detection_percent" ? 100 : undefined, xLabel: "log10(input counts + 1)", yLabel: "log10(detected genes + 1)", valueLabel, caption: `${profile.sample} · ${population}. Each tile aggregates cells; mean expression includes zeros. This is not a UMAP or a cell-type map.`});
  if (!keepView) mountHistogram($("gene-histogram"), profile.distribution, `${profile.gene.symbol} · ${profile.gene.id} expression`, null, null, {afterName: population, xLabel: "ln(1 + raw gene counts)", caption: `All input cells in ${profile.sample}${profile.state === "all" ? "" : " compared with " + population.toLowerCase()}. Counts are original input expression, including zeros.`, rangeFormat: (left, right) => `${number(Math.max(0, Math.expm1(left)))} – ${number(Math.expm1(right))} raw counts`});
  $("gene-basis").textContent = profile.basis;
}

function syncGeneExplorer() {
  for (const option of $("gene-state").options) option.disabled = option.value !== "all" && !report.filtered;
  if (!report.filtered) $("gene-state").value = "all";
  renderPins();
  if (!genesReady) {
    genesReady = true;
    $("gene-status").textContent = "Search for a feature, select an abundant gene below, or open an ID from a table.";
    searchGenes().catch(geneError);
  }
  if (selectedGene) loadGeneProfile().catch(geneError);
}

function renderDecisions() {
  const rules = report.thresholds || [];
  if (!rules.length) {
    $("thresholds-report").innerHTML = empty("Thresholds have not been resolved yet. If paused after metrics, continue to threshold decisions above.");
    return;
  }
  const cards = rules.map((rule) => {
    const threshold = rule.parameter === "doublet" && rule.source === "Scrublet score only" ? "scoring only · no exclusion" : rule.value === null ? "no filter" : `${escapeHtml(rule.operator)} ${number(rule.value)} ${escapeHtml(rule.unit || "")} triggers exclusion`;
    const impact = rule.parameter === "min_cells_per_gene" ? `<span>Genes removed: ${number(rule.failed_genes)}</span>` : `<span>Input median: ${number(rule.input_median)}</span><span>Fails: ${number(rule.failed_cells)} (${percent(rule.failed_cells, rule.sample_cells)})</span><span>Fails only this rule: ${number(rule.unique_failures)}</span>`;
    const evidence = (rule.evidence || []).length ? '<details><summary>Measured evidence</summary>' + table(["Reference", "Sample", "Metric", "Statistic", "Value", "Unit", "Population"], rule.evidence.map((fact) => [fact.id, fact.sample, fact.metric, fact.statistic, number(fact.value), fact.unit, fact.population])) + "</details>" : "";
    const percentile = rule.percentile === null || rule.percentile === undefined ? "" : `<p class="hint">Verified percentile: ${number(rule.percentile)}</p>`;
    const missing = (rule.missing_information || []).length ? `<p class="hint">Information that would help: ${escapeHtml(rule.missing_information.join("; "))}</p>` : "";
    return `<article class="threshold-decision"><h3>${escapeHtml(rule.sample)} · ${escapeHtml(rule.label)}</h3><div class="source">${escapeHtml(rule.source)} · ${escapeHtml(rule.method || "not recorded")} · ${escapeHtml(rule.parameter)} ${threshold}</div><p>${escapeHtml(rule.rationale)}</p><div class="evidence">${impact}</div>${percentile}${evidence}${missing}</article>`;
  });
  $("thresholds-report").innerHTML = '<div class="threshold-cards">' + cards.join("") + "</div>";
}

function renderDoublets() {
  const result = report?.doublets;
  $("doublet-charts").replaceChildren();
  if (!result || result.mode === "off") {
    $("doublet-summary").innerHTML = empty(run.request.doublets?.mode && run.request.doublets.mode !== "off" ? "Doublet analysis is selected and has not completed yet." : "Doublet analysis is Off. Enable Score only or Remove predicted doublets under Edit filters and create a revision.");
    return;
  }
  const sample = $("sample-select").value;
  const selectedGroups = sample ? report.samples[sample]?.doublet_groups : null;
  const groups = Object.entries(result.groups).filter(([group]) => !selectedGroups || selectedGroups.includes(group));
  $("doublet-summary").innerHTML = `<p class="hint">${escapeHtml(result.basis)} Mode: ${escapeHtml(result.mode)}. Expected rate: ${number(result.expected_rate)} · grouping column: ${escapeHtml(result.batch_key)}. Capture distributions include every cell in that capture, including samples sharing a capture.</p>` + table(["Library", "Input cells", "Scored cells", "Threshold", "Threshold source", "Predicted doublets", "Without a call"], groups.map(([group, row]) => [group, number(row.input_cells), number(row.scored_cells), number(row.threshold), row.threshold_source, number(row.predicted_doublets), number(row.unassessed_cells)])) + result.warnings.map((warning) => `<p class="warning">${escapeHtml(warning)}</p>`).join("");
  for (const [group, row] of groups) {
    if (!row.observed) continue;
    const holder = document.createElement("div"); $("doublet-charts").append(holder);
    const observed = row.observed.histogram, simulated = row.simulated.histogram;
    QCPlots.mount(holder, {type: "histogram", title: "Doublet scores · " + group, edges: observed.edges,
      series: [{name: "Observed", counts: observed.counts, color: "#6078cb"}, {name: "Simulated doublets", counts: simulated.counts, color: "#e09b42"}],
      x: [0, 1], y: [0, Math.max(1, ...observed.counts, ...simulated.counts) * 1.06], xLabel: "Scrublet score", yLabel: "Transcriptomes",
      limits: [{label: row.threshold_source, value: row.threshold}], caption: `${number(row.scored_cells)} observed cells scored. Simulation includes additional artificial transcriptomes. Inspect separation and threshold; predictions are not confirmed identities.`});
  }
}

function renderReport() {
  const metricWarnings = (run.metrics?.warnings || []).map((warning) => report?.doublets?.mode && report.doublets.mode !== "off" && warning === "Doublets, ambient RNA and empty-droplet cell calling are not assessed." ? "Ambient RNA and empty-droplet cell calling are not assessed. Current doublet coverage is reported in Cell QC." : warning);
  $("warnings").innerHTML = metricWarnings.map((warning) => `<p class="warning">${escapeHtml(warning)}</p>`).join("");
  if (!run.qc_engine_version) $("warnings").innerHTML += '<p class="warning">Legacy run: any recorded model explanations are unverified. Review all filtering modes when creating a revision; unset Auto choices become Off.</p>';
  if (!report) {
    $("stats").innerHTML = empty("No metrics checkpoint yet. This page will update as the analysis progresses.");
    for (const id of ["thresholds-report", "metric-charts", "gene-groups", "annotation-summary", "coverage"]) $(id).innerHTML = empty("Available after the corresponding QC checkpoint.");
    QCReview.render(run, report);
    return;
  }
  $("warnings").innerHTML += (report.flags || []).map((warning) => `<p class="warning">${escapeHtml(warning)}</p>`).join("");
  const totals = report.totals;
  $("report-phase").textContent = run.status === "completed" ? "Saved QC results" : report.filtered ? "Saved filtering preview" : "Input metrics · filtering pending";
  $("sample-summary").innerHTML = table(["Sample", "Input cells", "Retained", "Removed", "% retained", "Input counts", "Final counts"], Object.entries(report.samples).map(([sample, data]) => [sample, number(data.before), number(data.retained), number(data.removed), percent(data.retained, data.before), number(data.input_counts), number(data.final_counts)]));
  const previousSample = $("sample-select").value;
  const firstSampleList = !$("sample-select").options.length;
  $("sample-select").replaceChildren(new Option("All samples (combined)", ""));
  $("record-sample").replaceChildren(new Option("All samples", ""));
  for (const sample of Object.keys(report.samples)) {
    $("sample-select").add(new Option(sample, sample));
    $("record-sample").add(new Option(sample, sample));
  }
  if (Object.hasOwn(report.samples, previousSample)) $("sample-select").value = previousSample;
  else if (firstSampleList && Object.keys(report.samples).length === 1) $("sample-select").value = Object.keys(report.samples)[0];
  renderDistributions();
  renderDiagnostics();
  renderDecisions();
  syncGeneExplorer();
  renderDoublets();
  QCWorkspace.update(run, report);
  QCReview.render(run, report);
  $("gene-groups").innerHTML = table(["Symbol group", "Input genes", "Retained genes", "Removed genes", "Input counts", "% input counts", "Final counts"], report.gene_categories.map((group) => [group.label, number(group.before), number(group.retained), number(group.removed), number(group.input_counts), percent(group.input_counts, totals.input_counts), number(group.final_counts)]));
  mountHistogram($("gene-prevalence"), report.gene_prevalence, "Cells detecting each gene", null, null, {yLabel: "Genes"});
  if (!report.filtered) $("removed-genes").innerHTML = empty("Removed genes will be listed after the filtering preview.");
  else if (report.top_removed_genes.length) $("removed-genes").innerHTML = table(["Gene ID", "Symbol", "Input counts", "Detecting cells before", "After cell filtering"], report.top_removed_genes.map((gene) => [{gene: gene.gene_id, text: gene.gene_id}, gene.symbol, number(gene.input_counts), number(gene.cells_before), number(gene.cells_after_cell_filter)]));
  else $("removed-genes").innerHTML = empty(totals.genes_before === totals.genes_retained ? run.resolved_thresholds?.min_cells === null ? "No genes removed. Gene-prevalence filtering is Off; cell removal is shown separately." : "No genes fell below the selected gene-prevalence threshold." : "This saved report has no ranked removed-gene records. Inspect the gene records under Methods & export.");
  $("abundant-genes").innerHTML = table(["Gene ID", "Symbol", "Input counts", "% of all input counts"], report.top_expressed_genes.map((gene) => [{gene: gene.gene_id, text: gene.gene_id}, gene.symbol, number(gene.counts), number(gene.fraction_pct) + "%"]));
  $("annotation-summary").innerHTML = report.annotations.length ? table(["Metadata column", "Sample", "Supplied label", "Input cells", "Retained", "Removed", "% retained"], report.annotations.map((item) => [item.column, item.sample, item.label, number(item.before), number(item.retained), number(item.removed), percent(item.retained, item.before)])) : empty("No supported cell-type annotations were supplied. Supply a cell_type, celltype, cell_type_annotation or annotation column in cell metadata to inspect removal by existing labels. No identities are inferred.");
  $("coverage").innerHTML = table(["Assessment", "Status"], [["Raw-count and identifier validation", "Performed at import; integer-like values cannot prove biological rawness"], ["Zero-count input cells", number(totals.zero_count_cells)], ["Unexpressed input genes", number(totals.unexpressed_genes)], ["Counts removed with cells", number(totals.counts_removed_with_cells)], ["Counts removed with gene filtering", number(totals.counts_removed_with_genes)], ["Mitochondrial symbol matching", `${run.metrics.mt_genes} matching genes · prefix ${run.request.mt_prefix || "disabled"}`], ["Ribosomal pattern", "Whole uppercase symbols: RPS/RPL + digits + optional single-letter suffix; RPLP0–2; RPSA. Not exhaustive."], ["Haemoglobin pattern", "Explicit human/mouse symbol list; not exhaustive. See exact matching rules below."], ["Doublet detection", report.doublets ? `${report.doublets.mode} · review library coverage, thresholds and unresolved calls above` : "Off or not yet completed; see Doublet analysis"], ["Ambient RNA correction", "Not assessed"], ["Empty-droplet calling", "Not assessed; use already cell-called counts where appropriate"], ["Biological cell-type inference", "Not assessed"], ["Optional local advice", "Read-only interpretation; does not change this analysis"]]);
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
  $("record-table").innerHTML = table(data.columns, data.rows.map((row) => data.columns.map((column) => $("record-kind").value === "genes" && column === "gene_id" ? {gene: row[column], text: row[column]} : row[column])));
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

async function controlRun(action) {
  try { message(); await api(`/api/runs/${runId}/${action}`, {}); await refresh(); }
  catch (error) { message(error.message); }
}

function exportSaved() {
  if (revising || $("export-results").disabled) return;
  if (!run.artifacts.includes("export/filtered_counts.h5ad")) return controlRun("resume");
  const link = document.createElement("a");
  link.href = `/api/runs/${runId}/artifacts/export/filtered_counts.h5ad`;
  link.download = "filtered_counts.h5ad";
  link.click();
}

function requestExport() {
  if (!QCWorkspace.dirty) return exportSaved();
  $("export-saved-description").textContent = `Saved run ${runId.slice(0, 8)} retains ${number(run.preview.cells_retained)} of ${number(run.preview.cells_before)} cells. Exporting it excludes your draft changes.`;
  $("apply-export").disabled = $("ws-apply").disabled || !$("qc-settings").checkValidity();
  $("export-draft-status").textContent = $("apply-export").disabled ? "Finish previewing a valid draft before applying it." : "";
  $("export-choice").showModal();
}

$("export-results").addEventListener("click", requestExport);
$("cancel-export").addEventListener("click", () => $("export-choice").close());
$("saved-export").addEventListener("click", () => { $("export-choice").close(); exportSaved(); });
$("apply-export").addEventListener("click", () => {
  $("export-choice").close();
  if (QCWorkspace.dirty && !$("ws-apply").disabled && $("qc-settings").checkValidity()) createRevision(true);
});
for (const id of ["files", "technical-files"]) $(id).addEventListener("click", event => {
  const link = event.target.closest("a[download]");
  if (!link || !QCWorkspace.dirty) return;
  if (link.download === "filtered_counts.h5ad") {
    event.preventDefault();
    requestExport();
  } else if (!window.confirm(`Download ${link.download} from saved run ${runId.slice(0, 8)} without your draft changes?`)) {
    event.preventDefault();
  }
});
for (const action of ["pause", "resume", "cancel"]) $(action).addEventListener("click", () => {
  if (action === "resume" && QCWorkspace.dirty) {
    if (run.completed.includes("preview")) return requestExport();
    if (!window.confirm("Continue with saved filters? Your draft changes will stay unapplied.")) return;
  }
  controlRun(action);
});
$("sample-select").addEventListener("change", () => { renderDistributions(); renderDoublets(); clearAdvice(); if (run) renderRun(); if (selectedGene) loadGeneProfile().catch(geneError); });
$("record-filters").addEventListener("submit", (event) => { event.preventDefault(); offset = 0; loadRecords().catch((error) => message(error.message)); });
$("previous-records").addEventListener("click", () => { offset = Math.max(0, offset - 50); loadRecords().catch((error) => message(error.message)); });
$("next-records").addEventListener("click", () => { if (hasMore) offset += 50; loadRecords().catch((error) => message(error.message)); });
$("record-kind").addEventListener("change", updateRecordControls);
$("gene-search").addEventListener("submit", (event) => { event.preventDefault(); clearTimeout(geneSearchTimer); searchGenes().catch(geneError); });
$("gene-query").addEventListener("input", () => { clearTimeout(geneSearchTimer); geneSearchRequest++; geneSearchTimer = setTimeout(() => searchGenes().catch(geneError), 300); });
$("gene-state").addEventListener("change", () => loadGeneProfile().catch(geneError));
$("gene-color").addEventListener("change", () => renderGeneProfile(true));
$("pin-gene").addEventListener("click", () => {
  if (!selectedGene) return;
  if (pinnedGenes.some((gene) => gene.id === selectedGene.id)) pinnedGenes = pinnedGenes.filter((gene) => gene.id !== selectedGene.id);
  else if (pinnedGenes.length < 12) pinnedGenes.push({...selectedGene});
  savePins();
});
document.addEventListener("click", (event) => {
  const button = event.target.closest("button.gene-link[data-gene-id]");
  if (button) selectGene({id: button.dataset.geneId}, true).catch(geneError);
});
function clearAdvice() {
  adviceVersion++;
  adviceHistory = [];
  $("advice-messages").replaceChildren();
  $("advice-status").textContent = "Chat cleared. New questions use the selected sample and latest saved checkpoint.";
}

async function createRevision(exportAfterPreview) {
  if (revising) return;
  if ($("filter-dialog").open) $("filter-dialog").close();
  revising = true;
  renderRun();
  try {
    message();
    const revision = await api(`/api/runs/${runId}/revise`, {...run.request, model: null, ...thresholdSettings(), ...QCWorkspace.settings(), pause_after_metrics: false, pause_after_preview: !exportAfterPreview});
    location.assign(`/?run=${revision.id}`);
  } catch (error) { message(error.message); }
  finally { revising = false; renderRun(); }
}

$("qc-settings").addEventListener("submit", event => {
  event.preventDefault();
  createRevision(false);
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
  if (!$("sample-select").value) { $("advice-status").textContent = "Choose an individual sample for local advice."; return; }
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
document.addEventListener("run-renamed", event => { if (run?.id === event.detail.id) { run.name = event.detail.name; renderRun(); } });
document.addEventListener("run-actions-error", event => message(event.detail));
QCReview.initialize();
refresh();
setInterval(() => {
  if (!document.hidden && (!report || !["completed", "cancelled"].includes(run?.status))) refresh();
}, 2500);
document.addEventListener("visibilitychange", () => { if (!document.hidden) refresh(); });
