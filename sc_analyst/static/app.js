"use strict";

const $ = (id) => document.getElementById(id);
const fields = {
  min_genes: "Minimum genes / cell", max_genes: "Maximum genes / cell",
  min_counts: "Minimum counts / cell", max_counts: "Maximum counts / cell",
  max_pct_mt: "Maximum mitochondrial %", min_cells_per_gene: "Minimum cells / gene",
};
const stages = {import: "Import counts", metrics: "QC metrics", plan: "Generate code", preview: "Preview filters", export: "Export results"};
let selected = null;
let currentRun = null;
let browsing = "";
let polling = false;
let submitting = false;
let availableModels = [];
const number = (value) => Number(value).toLocaleString(undefined, {maximumFractionDigits: 2});

function message(text = "") {
  $("message").textContent = text;
  $("message").hidden = !text;
}

async function api(path, body) {
  const response = await fetch(path, body === undefined ? {} : {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body)});
  const result = await response.json();
  if (!response.ok) throw new Error(typeof result.detail === "string" ? result.detail : JSON.stringify(result.detail || result));
  return result;
}

function renderFields() {
  for (const [key, label] of Object.entries(fields)) {
    const container = document.createElement("div");
    container.className = "threshold-field";
    container.innerHTML = `<label for="${key}-mode">${label}</label><select id="${key}-mode" aria-label="${label} mode"><option value="auto">Auto · local LLM</option><option value="value">Value · user specified</option><option value="off">Off · no filter</option></select><input id="${key}" type="number" min="${key === "min_cells_per_gene" ? 1 : 0}" ${key === "max_pct_mt" ? 'max="100"' : ""} step="${key.includes("genes") || key === "min_cells_per_gene" ? "1" : "any"}" aria-label="${label} value" placeholder="LLM decides" disabled>`;
    $("thresholds").append(container);
    $(key + "-mode").addEventListener("change", () => {
      const manual = $(key + "-mode").value === "value";
      $(key).disabled = !manual;
      $(key).required = manual;
      $(key).placeholder = manual ? "Enter threshold" : $(key + "-mode").value === "off" ? "Disabled" : "LLM decides";
    });
  }
}

function requestFromForm() {
  const thresholds = {};
  const disabled = [];
  for (const key of Object.keys(fields)) {
    const mode = $(key + "-mode").value;
    thresholds[key] = mode === "value" ? Number($(key).value) : null;
    if (mode === "off") disabled.push(key);
  }
  if (!$("model").value && Object.keys(fields).some((key) => $(key + "-mode").value === "auto")) {
    throw new Error("Select an installed local model for Auto thresholds, or change every threshold to Value or Off.");
  }
  return {input_path: $("input-path").value.trim(), metadata_path: $("metadata-path").value.trim() || null,
    counts_layer: $("counts-layer").value.trim() || null, mt_prefix: $("mt-prefix").value,
    model: $("model").value || null, thresholds, disabled,
    dataset_context: {species: $("context-species").value.trim() || null, tissue: $("context-tissue").value.trim() || null, preparation: $("context-preparation").value, assay: $("context-assay").value.trim() || null, notes: $("context-notes").value.trim() || null},
    pause_after_metrics: $("pause-metrics").checked, pause_after_preview: $("pause-preview").checked};
}

function fillForm(request) {
  $("input-path").value = request.input_path;
  $("metadata-path").value = request.metadata_path || "";
  $("counts-layer").value = request.counts_layer || "";
  $("mt-prefix").value = request.mt_prefix;
  const context = request.dataset_context || {};
  $("context-species").value = context.species || "";
  $("context-tissue").value = context.tissue || "";
  $("context-preparation").value = context.preparation || "unknown";
  $("context-assay").value = context.assay || "";
  $("context-notes").value = context.notes || "";
  if (request.model && ![...$("model").options].some((option) => option.value === request.model)) {
    $("model").add(new Option(request.model + " (not currently available)", request.model));
  }
  $("model").value = request.model || "";
  $("pause-metrics").checked = request.pause_after_metrics;
  $("pause-preview").checked = request.pause_after_preview;
  for (const key of Object.keys(fields)) {
    $(key).value = request.thresholds[key] ?? "";
    $(key + "-mode").value = request.disabled.includes(key) ? "off" : request.thresholds[key] === null ? "auto" : "value";
    $(key + "-mode").dispatchEvent(new Event("change"));
  }
}

async function refreshModels() {
  const previous = $("model").value;
  const result = await api("/api/models");
  availableModels = result.models;
  $("model").replaceChildren(new Option("Manual settings only", ""));
  for (const model of availableModels) $("model").add(new Option(`${model.name} · ${number(model.size / 1e9)} GB`, model.name));
  if (previous && !availableModels.some((model) => model.name === previous)) $("model").add(new Option(previous + " (unavailable)", previous));
  $("model").value = previous;
  $("model-status").textContent = result.error || (result.models.length ? `${result.models.length} installed local model(s)` : "No models installed. See README for the explicit download step.");
}

async function refreshHistory() {
  const runs = await api("/api/runs");
  $("history").replaceChildren();
  for (const run of runs) {
    const button = document.createElement("button");
    button.className = "history-item" + (run.id === selected ? " active" : "");
    const title = document.createElement("span");
    title.textContent = run.request.input_path + (run.parent_id ? " · revision" : "");
    const detail = document.createElement("small");
    detail.textContent = `${run.status.replaceAll("_", " ")} · ${new Date(run.created_at).toLocaleString()}`;
    button.append(title, detail);
    button.addEventListener("click", () => loadRun(run.id, true).catch((error) => message(error.message)));
    $("history").append(button);
  }
}

function renderRun(run) {
  currentRun = run;
  $("workspace").hidden = false;
  $("run-id").textContent = `Run ${run.id.slice(0, 8)}` + (run.parent_id ? ` · from ${run.parent_id.slice(0, 8)}` : "");
  $("run-button").textContent = "Create QC revision";
  $("status").textContent = run.status.replaceAll("_", " ");
  $("stages").innerHTML = Object.entries(stages).map(([key, label]) => `<div class="stage ${run.completed.includes(key) ? "done" : run.stage === key ? "running" : ""}">${run.completed.includes(key) ? "✓ " : ""}${label}</div>`).join("");
  const started = run.events.filter((event) => event.event === "started" && event.stage === run.stage).at(-1);
  const elapsed = (started ? ` · ${Math.max(0, Math.floor((Date.now() - Date.parse(started.at)) / 1000))} seconds elapsed` : "") + (run.planner_progress ? ` · step ${run.planner_progress.step}: ${run.planner_progress.detail}` : "");
  const noFilters = run.resolved_thresholds && run.resolved_thresholds.min_cells === null && Object.values(run.resolved_thresholds.samples).every((bounds) => Object.values(bounds).every((value) => value === null));
  $("progress-detail").textContent = run.error || (noFilters && ["paused", "completed"].includes(run.status) ? "No QC filters were selected. Every input cell and gene is retained. Create a revision to replan; continuing uses the unchanged saved policy." : run.pause_reason || (run.status === "pause_requested" ? "Pause requested; finishing the current stage before checkpointing." : run.status === "completed" ? "QC complete. Filtered counts and reports are ready to download." : run.stage ? `${stages[run.stage]}${elapsed}. No runtime limit is imposed.` : run.status));
  $("resume").textContent = run.status === "failed" ? "Retry from checkpoint" : noFilters ? "Continue without filtering" : "Resume saved settings";
  $("pause").disabled = run.status !== "running";
  $("resume").disabled = !["paused", "failed"].includes(run.status);
  $("cancel").disabled = !["running", "pause_requested"].includes(run.status);
  $("run-button").disabled = ["running", "pause_requested", "cancelling"].includes(run.status) || submitting;
  $("qc-link").href = `/qc/${run.id}`;
  $("qc-summary").textContent = noFilters ? "No filtering thresholds selected. Open the QC report to review the reasons or revise the analysis." : run.preview ? `${number(run.preview.cells_retained)} / ${number(run.preview.cells_before)} cells and ${number(run.preview.genes_retained)} / ${number(run.preview.genes_before)} genes retained. Explore decisions, exclusions and before/after diagnostics.` : run.metrics ? `${number(run.metrics.n_cells)} cells · ${number(run.metrics.n_genes)} genes. Open the report to inspect metrics and continue from the checkpoint.` : "The report is available now; diagnostics appear as each stage completes.";
}

async function loadRun(id, populate = false) {
  selected = id;
  localStorage.setItem("sc_analyst_run", id);
  const run = await api(`/api/runs/${id}`);
  if (selected !== id) return;
  if (populate) fillForm(run.request);
  renderRun(run);
  await refreshHistory();
}

async function browse(path = "") {
  const listing = await api(`/api/files?path=${encodeURIComponent(path)}`);
  browsing = listing.path === "." ? "" : listing.path;
  $("browser-path").textContent = "/data/" + browsing;
  $("browser-entries").replaceChildren();
  for (const entry of listing.entries) {
    const button = document.createElement("button");
    button.textContent = (entry.directory ? "Folder · " : "File · ") + entry.name;
    button.addEventListener("click", () => {
      if (entry.directory) browse(entry.path).catch((error) => message(error.message));
      else { $("input-path").value = entry.path; $("file-dialog").close(); }
    });
    $("browser-entries").append(button);
  }
  if (!$("file-dialog").open) $("file-dialog").showModal();
}

$("setup").addEventListener("submit", async (event) => {
  event.preventDefault();
  if (submitting) return;
  submitting = true;
  $("run-button").disabled = true;
  try {
    message();
    const run = await api(selected ? `/api/runs/${selected}/revise` : "/api/runs", requestFromForm());
    await loadRun(run.id, true);
  } catch (error) { message(error.message); }
  finally { submitting = false; $("run-button").disabled = currentRun ? ["running", "pause_requested", "cancelling"].includes(currentRun.status) : false; }
});
for (const action of ["pause", "resume", "cancel"]) $(action).addEventListener("click", async () => {
  try { message(); await api(`/api/runs/${selected}/${action}`, {}); await loadRun(selected); }
  catch (error) { message(error.message); }
});
$("new-run").addEventListener("click", () => {
  selected = null;
  currentRun = null;
  localStorage.removeItem("sc_analyst_run");
  $("setup").reset();
  for (const key of Object.keys(fields)) $(key + "-mode").dispatchEvent(new Event("change"));
  $("workspace").hidden = true;
  $("run-id").textContent = "New analysis";
  $("run-button").textContent = "Run QC";
  $("run-button").disabled = false;
  message();
  refreshHistory().catch((error) => message(error.message));
});
$("refresh-models").addEventListener("click", () => refreshModels().catch((error) => message(error.message)));
$("browse").addEventListener("click", () => browse().catch((error) => message(error.message)));
$("close-browser").addEventListener("click", () => $("file-dialog").close());
$("browser-up").addEventListener("click", () => browse(browsing.split("/").slice(0, -1).join("/")).catch((error) => message(error.message)));
$("use-folder").addEventListener("click", () => { $("input-path").value = browsing || "."; $("file-dialog").close(); });
renderFields();
Promise.allSettled([refreshModels(), refreshHistory()]).then((results) => {
  for (const result of results) if (result.status === "rejected") message(result.reason.message);
  const saved = new URLSearchParams(location.search).get("run") || localStorage.getItem("sc_analyst_run");
  if (saved) loadRun(saved, true).catch((error) => message(error.message));
});
setInterval(async () => {
  if (polling || document.hidden) return;
  polling = true;
  try { if (selected) await loadRun(selected); else await refreshHistory(); }
  catch (error) { message(error.message); }
  finally { polling = false; }
}, 2500);
