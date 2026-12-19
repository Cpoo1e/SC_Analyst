"use strict";

const $ = (id) => document.getElementById(id);
const stages = {import: "Import counts", metrics: "QC metrics", doublets: "Doublet scoring", plan: "Build QC rules", preview: "Preview filters", export: "Export results"};
let selected = null;
let currentRun = null;
let browsing = "";
let browseTarget = null;
let polling = false;
let submitting = false;
let runRequest = 0, historyRequest = 0, historyKey = "";
const initialPage = new URLSearchParams(location.search);
let home = !initialPage.has("run") && !initialPage.has("new");
const number = (value) => Number(value).toLocaleString(undefined, {maximumFractionDigits: 2});

function message(text = "") {
  $("message").textContent = text;
  $("message").hidden = !text;
}

function requestFromForm() {
  return {...SampleInputs.settings(), mt_prefix: $("mt-prefix").value,
    ...thresholdSettings(),
    dataset_context: {species: $("context-species").value.trim() || null, tissue: $("context-tissue").value.trim() || null, preparation: $("context-preparation").value, assay: $("context-assay").value.trim() || null, notes: $("context-notes").value.trim() || null},
    pause_after_metrics: $("pause-metrics").checked, pause_after_preview: $("pause-preview").checked};
}

function fillForm(request) {
  $("mt-prefix").value = request.mt_prefix;
  const context = request.dataset_context || {};
  $("context-species").value = context.species || "";
  $("context-tissue").value = context.tissue || "";
  $("context-preparation").value = context.preparation || "unknown";
  $("context-assay").value = context.assay || "";
  $("context-notes").value = context.notes || "";
  $("pause-metrics").checked = request.pause_after_metrics;
  $("pause-preview").checked = request.pause_after_preview;
  fillThresholdSettings(request);
  SampleInputs.fill(request);
}

async function refreshHistory() {
  const version = ++historyRequest;
  let projects;
  try { projects = await api("/api/projects"); }
  catch (error) { if (version === historyRequest) throw error; return; }
  if (version !== historyRequest) return;
  const key = JSON.stringify([selected, home, projects]);
  if (key === historyKey) return;
  historyKey = key;
  $("history").replaceChildren();
  $("project-list").replaceChildren();
  if (home) {
    if (!projects.length) {
      home = false;
      return;
    }
    $("setup-card").hidden = true;
    $("project-library").hidden = false;
    $("workspace-label").textContent = "LOCAL WORKSPACE";
    $("setup-heading").textContent = $("workspace-context").textContent = "Projects";
    $("setup-description").textContent = "Open a dataset to continue from its latest version or explore earlier branches.";
  }
  for (const project of projects) {
    const id = project.latest_id;
    const url = project.completed?.includes("plan") ? `/qc/${id}` : `/?run=${id}`;
    const count = project.version_count + (project.version_count === 1 ? " version" : " versions");
    const status = project.status.replaceAll("_", " ");
    const date = new Date(project.created_at).toLocaleString();
    for (const main of home ? [true, false] : [false]) {
      const row = document.createElement("div");
      row.className = "history-row";
      const link = document.createElement("a");
      link.className = "history-item" + (project.id === (currentRun?.project_id || selected) || id === selected ? " active" : "");
      link.href = url;
      link.title = project.source;
      const title = document.createElement("span");
      title.textContent = project.name;
      const detail = document.createElement("small");
      const latest = project.latest_name ? project.latest_name + " · " : "";
      detail.textContent = main ? `${project.source} · ${count} · ${date}` : `${latest}${count} · ${status}`;
      link.append(title, detail);
      if (main) {
        const result = document.createElement("span");
        const stats = project.retention;
        const retention = stats?.cells_retained == null ? "" : ` · ${number(stats.cells_retained)} / ${number(stats.cells_before)} cells`;
        result.textContent = `V${project.version} · ${latest}${status}${retention}`;
        link.append(result);
      }
      const actions = document.createElement("button");
      actions.type = "button"; actions.className = "history-actions icon-button"; actions.textContent = "⋯";
      actions.setAttribute("aria-label", "Project options for " + project.name); actions.title = "Project options";
      actions.setAttribute("aria-haspopup", "dialog"); actions.setAttribute("aria-controls", "run-options"); actions.dataset.runId = project.id;
      actions.addEventListener("click", () => RunActions.open(project, actions));
      row.append(link, actions);
      $(main ? "project-list" : "history").append(row);
    }
  }
}

function renderRun(run) {
  home = false;
  $("project-library").hidden = true;
  QCConsole.selectRun(run);
  ProjectHistory.update(run);
  currentRun = run;
  $("setup-heading").textContent = $("workspace-context").textContent = run.name || "Analysis settings";
  $("setup-description").textContent = "Edit the inputs or rules to create a new revision.";
  $("workspace").hidden = false;
  $("run-id").hidden = false;
  $("run-id").textContent = `Run ${run.id.slice(0, 8)}` + (run.parent_id ? ` · from ${run.parent_id.slice(0, 8)}` : "");
  $("run-button").textContent = "Create QC revision";
  $("status").textContent = run.status.replaceAll("_", " ");
  $("status").dataset.status = run.status;
  $("stages").innerHTML = Object.entries(stages).filter(([key]) => key !== "doublets" || run.request.doublets?.mode && run.request.doublets.mode !== "off").map(([key, label]) => `<div class="stage ${run.completed.includes(key) ? "done" : run.stage === key ? "running" : ""}">${run.completed.includes(key) ? "✓ " : ""}${label}</div>`).join("");
  const started = run.events.filter((event) => event.event === "started" && event.stage === run.stage).at(-1);
  const elapsed = (started ? ` · ${Math.max(0, Math.floor((Date.now() - Date.parse(started.at)) / 1000))} seconds elapsed` : "");
  const noFilters = run.request.doublets?.mode !== "remove" && run.resolved_thresholds && run.resolved_thresholds.min_cells === null && Object.values(run.resolved_thresholds.samples).every((bounds) => Object.values(bounds).every((value) => value === null));
  $("progress-detail").textContent = run.error || (noFilters && ["paused", "completed"].includes(run.status) ? "No QC filters will be applied. Every input cell and gene is retained. Create a revision to replan; continuing uses the unchanged saved policy." : run.pause_reason || (run.status === "pause_requested" ? "Pause requested; finishing the current stage before checkpointing." : run.status === "completed" ? "QC complete. Filtered counts and reports are ready to download." : run.stage ? `${stages[run.stage]}${elapsed}. No runtime limit is imposed.` : run.status));
  $("resume").textContent = run.status === "failed" ? "Retry from checkpoint" : noFilters ? "Continue without filtering" : "Resume saved settings";
  if (run.status === "paused" && run.completed.includes("metrics") && !run.completed.includes("plan")) {
    $("resume").textContent = run.request.doublets?.mode && run.request.doublets.mode !== "off" && !run.completed.includes("doublets") ? "Continue to doublet scoring" : "Build QC rules";
    $("progress-detail").textContent += " The QC report becomes available after Build QC rules completes.";
  }
  $("pause").disabled = run.status !== "running";
  const needsRevision = !run.qc_engine_version && !run.completed.includes("plan");
  $("legacy-settings-note").hidden = Boolean(run.qc_engine_version);
  $("resume").disabled = needsRevision || !["paused", "failed"].includes(run.status);
  if (needsRevision) $("resume").textContent = "Create revision to choose filters";
  if (run.preview?.empty_result) {
    $("resume").disabled = true;
    $("resume").textContent = "Revise filters before exporting";
    $("progress-detail").textContent = "These filters leave no cells or genes. Create a revision before exporting.";
  }
  $("cancel").disabled = !["running", "pause_requested"].includes(run.status);
  $("resume").hidden = !["paused", "failed"].includes(run.status);
  $("pause").hidden = !["running", "pause_requested"].includes(run.status);
  $("cancel").hidden = !["running", "pause_requested"].includes(run.status);
  $("run-button").disabled = ["running", "pause_requested", "cancelling"].includes(run.status) || submitting;
  $("report-entry").hidden = !run.completed.includes("plan");
  $("qc-link").href = run.completed.includes("plan") ? `/qc/${run.id}` : "/";
  $("qc-summary").textContent = noFilters ? "No filtering bounds are active. Open the QC report to review the reasons or revise the analysis." : run.preview ? `${number(run.preview.cells_retained)} / ${number(run.preview.cells_before)} cells and ${number(run.preview.genes_retained)} / ${number(run.preview.genes_before)} genes retained. Explore decisions, exclusions and before/after diagnostics.` : run.metrics ? `${number(run.metrics.n_cells)} cells · ${number(run.metrics.n_genes)} genes. Inspect the metrics before choosing or changing filters.` : "QC metrics are not ready yet.";
  SetupFlow.updateRun(run);
}

async function loadRun(id, populate = false) {
  const version = ++runRequest;
  selected = id;
  let run;
  try { run = await api(`/api/runs/${id}`); }
  catch (error) { if (version === runRequest && selected === id) throw error; return; }
  if (version !== runRequest || selected !== id) return;
  if (populate) {
    fillForm(run.request);
    history.replaceState(null, "", `/?run=${id}`);
  }
  renderRun(run);
  if (populate && (!run.completed.includes("plan") || ["running", "pause_requested", "cancelling"].includes(run.status))) SetupFlow.started(run);
  await refreshHistory();
}

async function browse(path = "", target = null) {
  if (window.scAnalyst && target && !path) {
    const selected = await window.scAnalyst.chooseInput(target.id === "metadata-path" || target.dataset.field === "metadata_path" ? "metadata" : "counts");
    if (selected) { target.value = selected; target.dispatchEvent(new Event("input", {bubbles: true})); }
    return;
  }
  if (target) browseTarget = target;
  browseTarget ||= $("input-path");
  const listing = await api(`/api/files?path=${encodeURIComponent(path)}`);
  browsing = listing.path === "." ? "" : listing.path;
  $("browser-path").textContent = browsing === "public" || browsing.startsWith("public/") ? "Public downloads / " + browsing.slice(7) : "/data/" + browsing;
  $("browser-entries").replaceChildren();
  for (const entry of listing.entries) {
    const button = document.createElement("button");
    button.textContent = (entry.directory ? "Folder · " : "File · ") + entry.name;
    button.addEventListener("click", () => {
      if (entry.directory) browse(entry.path).catch((error) => message(error.message));
      else { browseTarget.value = entry.path; browseTarget.dispatchEvent(new Event("input", {bubbles: true})); $("file-dialog").close(); }
    });
    $("browser-entries").append(button);
  }
  if (!$("file-dialog").open) $("file-dialog").showModal();
}

$("setup").addEventListener("keydown", event => {
  if (event.key === "Enter" && event.target.matches('input[type="search"]')) event.preventDefault();
});

$("setup").addEventListener("submit", async (event) => {
  event.preventDefault();
  if (submitting) return;
  if (!SetupFlow.ready()) { SetupFlow.next(); return; }
  if (!SetupFlow.validate()) return;
  submitting = true;
  $("run-button").disabled = true;
  try {
    message();
    const run = await api(selected ? `/api/runs/${selected}/revise` : "/api/runs", requestFromForm());
    await loadRun(run.id, true);
    SetupFlow.started(currentRun);
  } catch (error) { message(error.message); }
  finally { submitting = false; $("run-button").disabled = currentRun ? ["running", "pause_requested", "cancelling"].includes(currentRun.status) : false; }
});
for (const action of ["pause", "resume", "cancel"]) $(action).addEventListener("click", async () => {
  try { message(); await api(`/api/runs/${selected}/${action}`, {}); await loadRun(selected); SetupFlow.started(currentRun); }
  catch (error) { message(error.message); }
});
$("import-project").addEventListener("click", () => $("new-run").click());
$("new-run").addEventListener("click", () => {
  home = false;
  $("project-library").hidden = true;
  $("workspace-label").textContent = "QUALITY CONTROL";
  selected = null;
  currentRun = null;
  runRequest++;
  QCConsole.selectRun(null);
  ProjectHistory.update(null);
  history.replaceState(null, "", "/");
  $("setup-heading").textContent = $("workspace-context").textContent = "New analysis";
  $("setup-description").textContent = "Choose your data, set your options, then review and start.";
  $("setup").reset();
  SampleInputs.fill({});
  $("legacy-settings-note").hidden = true;
  for (const key of Object.keys(qcFields)) $(key + "-mode").dispatchEvent(new Event("change"));
  $("doublet-mode").dispatchEvent(new Event("change"));
  $("workspace").hidden = true;
  $("run-id").hidden = true;
  $("run-id").textContent = "";
  $("run-button").textContent = "Start QC";
  $("run-button").disabled = false;
  SetupFlow.reset();
  message();
  refreshHistory().catch((error) => message(error.message));
});
$("browse").addEventListener("click", () => browse("", $("input-path")).catch((error) => message(error.message)));
$("choose-local-data").addEventListener("click", () => { $("browse").click(); });
$("browse-metadata").addEventListener("click", () => browse("", $("metadata-path")).catch((error) => message(error.message)));
$("close-browser").addEventListener("click", () => $("file-dialog").close());
$("browser-up").addEventListener("click", () => browse(browsing.split("/").slice(0, -1).join("/")).catch((error) => message(error.message)));
$("use-folder").addEventListener("click", () => { const target = browseTarget || $("input-path"); target.value = browsing || "."; target.dispatchEvent(new Event("input", {bubbles: true})); $("file-dialog").close(); });
renderThresholdControls();
SetupFlow.initialize();
if (initialPage.has("new")) history.replaceState(null, "", "/");
document.addEventListener("project-renamed", () => refreshHistory().catch(error => message(error.message)));
document.addEventListener("run-renamed", event => {
  if (currentRun?.id === event.detail.id) { currentRun.name = event.detail.name; renderRun(currentRun); }
  refreshHistory().then(() => document.querySelector(`[data-run-id="${event.detail.id}"]`)?.focus()).catch(error => message(error.message));
});
document.addEventListener("run-removed", event => {
  refreshHistory().catch(error => message(error.message));
  message(event.detail.cleanup_pending ? "Run removed. Some files could not yet be deleted; cleanup will retry on restart." : "Run removed.");
});
document.addEventListener("run-actions-error", event => message(event.detail));
if (new URLSearchParams(location.search).get("cleanup_pending") === "1") message("Run removed. Some files could not yet be deleted; cleanup will retry on restart.");
refreshHistory().catch((error) => message(error.message)).then(() => {
  const saved = new URLSearchParams(location.search).get("run");
  if (saved) loadRun(saved, true).catch((error) => message(error.message));
});
setInterval(async () => {
  if (polling || document.hidden) return;
  polling = true;
  try { if (selected) await loadRun(selected); else await refreshHistory(); }
  catch (error) { message(error.message); }
  finally { polling = false; }
}, 2500);
