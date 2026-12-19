"use strict";

let datasetCatalog = null, datasetTransfer = null, datasetTimer = null, datasetSearching = false, datasetPollVersion = 0;
const datasetHistory = [], datasetMatrixSelections = new Map();

function datasetSize(bytes) {
  if (bytes === null || bytes === undefined) return "Size not supplied";
  const units = ["B", "KB", "MB", "GB", "TB"];
  let unit = 0;
  while (bytes >= 1024 && unit < units.length - 1) { bytes /= 1024; unit++; }
  return `${bytes.toLocaleString(undefined, {maximumFractionDigits: 1})} ${units[unit]}`;
}

function datasetNode(tag, text, className = "") {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function groupDatasetFiles(files) {
  const names = new Map(), bundles = new Map(), companions = new Set();
  for (const file of files) { const key = file.name.toLowerCase(); if (!names.has(key)) names.set(key, []); names.get(key).push(file); }
  for (const file of files) {
    const match = /^(.*)matrix\.mtx(?:\.gz)?$/i.exec(file.name);
    if (match && file.selectable) {
      const find = name => [name + ".tsv", name + ".tsv.gz"].flatMap(value => names.get(value.toLowerCase()) || []).filter(item => item.selectable);
      const barcodes = find(match[1] + "barcodes"), features = find(match[1] + "features");
      const genes = features.length ? features : find(match[1] + "genes");
      if (barcodes.length === 1 && genes.length === 1) {
        const members = [file, barcodes[0], genes[0]];
        companions.add(barcodes[0].id); companions.add(genes[0].id);
        bundles.set(file.id, {name: match[1].replace(/[_.-]+$/, "") || "10x count matrix", kind: "10x matrix + barcodes + features", files: members, selectable: true, size: members.every(item => item.size != null) ? members.reduce((sum, item) => sum + item.size, 0) : null});
      }
    }
  }
  return files.filter(file => !companions.has(file.id)).map(file => bundles.get(file.id) || {name: file.name, kind: file.kind, files: [file], selectable: file.selectable, size: file.size});
}

function datasetStep(step) {
  for (const name of ["find", "download", "select"]) {
    const item = $("dataset-step-" + name);
    if (name === step) item.setAttribute("aria-current", "step"); else item.removeAttribute("aria-current");
  }
}

async function searchDataset(accession, linked = false) {
  if (datasetSearching) return;
  if (linked && datasetCatalog) datasetHistory.push(datasetCatalog); else if (!linked) datasetHistory.length = 0;
  datasetSearching = true;
  $("dataset-search").disabled = true;
  $("dataset-search").textContent = "Searching…";
  $("dataset-results").setAttribute("aria-busy", "true");
  datasetCatalog = null;
  $("dataset-results").replaceChildren(); $("dataset-results").hidden = false;
  $("dataset-downloads").hidden = Boolean(datasetTransfer && !["queued", "downloading", "preparing"].includes(datasetTransfer.status));
  $("dataset-back").hidden = !datasetHistory.length;
  $("dataset-status").textContent = "Checking public repository records…";
  datasetStep("find");
  try {
    const catalog = await api(`/api/datasets/lookup?accession=${encodeURIComponent(accession.trim())}`);
    datasetCatalog = catalog;
    renderDatasetCatalog(catalog);
    $("dataset-status").textContent = catalog.studies.length ? "Choose the downloads you need. Archives are unpacked locally before you select samples." : "No matching public record was found. Check the accession and repository details.";
  } catch (error) { $("dataset-status").textContent = error.message; }
  finally { datasetSearching = false; $("dataset-search").disabled = false; $("dataset-search").textContent = "Find dataset"; $("dataset-results").setAttribute("aria-busy", "false"); }
}

function renderDatasetCatalog(catalog, studyIndex = -1) {
  const host = $("dataset-results"); host.replaceChildren(); host.hidden = false;
  if (studyIndex < 0) studyIndex = Math.max(0, catalog.studies.findIndex(study => study.files.some(file => file.selectable)));
  if (catalog.studies.length > 1) {
    const label = datasetNode("label", "Repository record"), select = document.createElement("select");
    select.id = "dataset-record";
    catalog.studies.forEach((study, index) => select.add(new Option(`${study.source} · ${study.accession}`, String(index))));
    select.value = String(studyIndex);
    select.addEventListener("change", () => renderDatasetCatalog(catalog, Number(select.value)));
    label.append(select); host.append(label);
  }
  const study = catalog.studies[studyIndex];
  if (study) {
    const section = datasetNode("section", undefined, "dataset-study");
    const link = datasetNode("a", `${study.source} · ${study.accession}`); link.href = study.url; link.target = "_blank"; link.rel = "noopener noreferrer";
    section.append(datasetNode("h3", study.title), link);
    if (study.organism) section.append(datasetNode("p", study.organism, "hint"));
    for (const warning of study.warnings) section.append(datasetNode("p", warning, "warning"));
    if (study.files.length) {
      const search = document.createElement("input"); search.type = "search"; search.placeholder = "Find a download…"; search.setAttribute("aria-label", "Filter repository files");
      const list = datasetNode("div", undefined, "dataset-files");
      for (const group of groupDatasetFiles(study.files)) {
        const label = datasetNode("label", undefined, "dataset-file");
        const input = document.createElement("input"); input.type = "checkbox"; input.value = group.files[0].id; input.dataset.fileIds = JSON.stringify(group.files.map(file => file.id)); input.disabled = !group.selectable;
        input.addEventListener("change", updateDatasetSelection);
        const text = datasetNode("span"); text.append(datasetNode("strong", group.name), datasetNode("small", `${datasetSize(group.size)} · ${group.kind}`));
        label.title = group.files.map(file => file.name).join("\n"); label.append(input, text); list.append(label);
      }
      search.addEventListener("input", () => { const query = search.value.toLowerCase().trim(); for (const label of list.children) label.hidden = !label.textContent.toLowerCase().includes(query); });
      section.append(search, list);
      if (study.files.some(file => file.selectable && /\.(zip|tgz|tar|gz)$/i.test(file.name))) {
        section.append(datasetNode("p", "Archives may expand well beyond the download size. Automatic extraction allows 64 GiB per selection and must leave 1 GiB free.", "hint"));
      }
      if (study.files.some(file => file.selectable)) {
        const footer = datasetNode("div", undefined, "dataset-action-bar");
        const note = datasetNode("span", "No files selected", "hint"); note.id = "dataset-file-count"; note.setAttribute("aria-live", "polite");
        const action = datasetNode("button", "Download selected", "primary"); action.id = "dataset-download"; action.type = "button"; action.disabled = true;
        action.addEventListener("click", startDatasetDownload); footer.append(note, action); section.append(footer);
      }
    } else section.append(datasetNode("p", "No count-file downloads were listed here. Try an individual sample or linked record below. Raw sequencing reads cannot be imported as counts.", "hint"));
    if (study.description) { const details = datasetNode("details"); details.append(datasetNode("summary", "About this study"), datasetNode("p", study.description, "hint")); section.append(details); }
    if (study.related.length) {
      const details = datasetNode("details"), select = document.createElement("select");
      details.open = !study.files.some(file => file.selectable);
      details.append(datasetNode("summary", "Individual samples & linked records"));
      select.setAttribute("aria-label", "Individual samples and linked records"); select.append(new Option(`Choose a record (${study.related.length})`, ""));
      for (const accession of study.related) select.append(new Option(accession, accession));
      select.addEventListener("change", () => { if (select.value) { $("dataset-accession").value = select.value; searchDataset(select.value, true); } });
      details.append(select); section.append(details);
    }
    host.append(section);
  }
  const details = datasetNode("details"), checked = datasetNode("ul", undefined, "dataset-checks hint");
  for (const item of catalog.checked) checked.append(datasetNode("li", `${item.source} · ${item.accession}: ${item.status}`));
  details.append(datasetNode("summary", "Repository checks"), checked); host.append(details);
  updateDatasetSelection();
}

function selectedDatasetFiles() {
  return [...new Set([...$("dataset-results").querySelectorAll("input[type=checkbox]:checked")].flatMap(input => JSON.parse(input.dataset.fileIds)))];
}

function updateDatasetSelection() {
  const button = $("dataset-download");
  if (!button) return;
  const selected = selectedDatasetFiles();
  const active = datasetTransfer && ["queued", "downloading", "preparing"].includes(datasetTransfer.status);
  button.disabled = !selected.length || Boolean(active);
  button.textContent = selected.length ? `Download selected (${selected.length} file${selected.length === 1 ? "" : "s"})` : "Download selected";
  $("dataset-file-count").textContent = `${selected.length} file${selected.length === 1 ? "" : "s"} selected`;
}

async function startDatasetDownload() {
  $("dataset-download").disabled = true;
  try {
    datasetTransfer = await api("/api/datasets/downloads", {catalog_id: datasetCatalog.id, file_ids: selectedDatasetFiles()});
    $("dataset-results").hidden = true;
    renderDatasetTransfer(datasetTransfer);
    await pollDatasetDownload();
  } catch (error) { $("dataset-status").textContent = error.message; }
  finally { updateDatasetSelection(); }
}

function renderDatasetTransfer(state) {
  const host = $("dataset-downloads"); host.replaceChildren(); host.hidden = false;
  const running = ["queued", "downloading", "preparing"].includes(state.status);
  datasetStep(state.status === "ready" ? "select" : "download");
  const heading = datasetNode("div", undefined, "section-heading");
  heading.append(datasetNode("h3", state.status === "ready" ? "Select samples" : state.status === "preparing" ? "Preparing count matrices" : "Dataset download"), datasetNode("span", state.accession, "hint")); host.append(heading);
  if (state.status !== "ready") {
    const bytes = state.files.reduce((sum, file) => sum + file.downloaded_bytes, 0);
    const total = state.files.every(file => file.size != null) ? state.files.reduce((sum, file) => sum + file.size, 0) : null;
    const progress = document.createElement("progress"); progress.setAttribute("aria-label", state.status === "preparing" ? "Preparing count matrices" : "Dataset download progress");
    if (total && state.status !== "preparing") { progress.max = total; progress.value = bytes; }
    host.append(progress, datasetNode("p", `${state.status} · ${datasetSize(bytes)} downloaded${total !== null ? ` of ${datasetSize(total)}` : " · total size unknown"}${state.current_file ? ` · ${state.current_file}` : ""}`, "hint"));
    if (state.status === "preparing") host.append(datasetNode("p", "Unpacking the selected files and locating count matrices. Large archives can take time.", "hint"));
  }
  if (state.error) host.append(datasetNode("p", state.error, "warning"));
  if (state.warnings.length) { const warnings = datasetNode("details"); warnings.append(datasetNode("summary", `Preparation notes (${state.warnings.length})`)); for (const warning of state.warnings) warnings.append(datasetNode("p", warning, "warning")); host.append(warnings); }
  if (running) {
    const cancel = datasetNode("button", "Cancel download"); cancel.type = "button";
    cancel.addEventListener("click", async () => { cancel.disabled = true; try { await api(`/api/datasets/downloads/${state.id}/cancel`, {}); $("dataset-status").textContent = "Cancellation requested; waiting for the current network read or archive block."; } catch (error) { $("dataset-status").textContent = error.message; cancel.disabled = false; } });
    host.append(cancel);
  }
  if (state.status === "ready" && state.candidates.length) {
    const picker = datasetNode("div"); picker.id = "dataset-sample-picker";
    const reopen = datasetNode("button", "Choose more samples", "text-button"); reopen.id = "dataset-edit-selection"; reopen.type = "button"; reopen.hidden = true;
    reopen.addEventListener("click", () => { picker.hidden = false; reopen.hidden = true; });
    picker.append(datasetNode("p", "Tick one or more matrices to add to this analysis. Review raw counts and any required AnnData counts layer before running QC.", "hint"));
    host.append(picker, reopen);
    const selected = datasetMatrixSelections.get(state.id) || new Set(); datasetMatrixSelections.set(state.id, selected);
    const tools = datasetNode("div", undefined, "sample-list-tools"), allLabel = datasetNode("label", undefined, "check");
    const all = document.createElement("input"); all.type = "checkbox"; all.id = "dataset-matrix-all"; allLabel.append(all, document.createTextNode("Select matrix files"));
    const search = document.createElement("input"); search.type = "search"; search.id = "dataset-matrix-search"; search.placeholder = "Find a sample…"; search.setAttribute("aria-label", "Find a prepared sample"); tools.append(allLabel, search); picker.append(tools);
    const list = datasetNode("div", undefined, "dataset-files dataset-matrices"); list.id = "dataset-matrices";
    const counter = datasetNode("span", "", "hint"); counter.id = "dataset-matrix-count"; counter.setAttribute("aria-live", "polite");
    const add = datasetNode("button", "Add to analysis", "primary"); add.id = "dataset-add-samples"; add.type = "button";
    const update = () => { add.disabled = !selected.size; add.textContent = selected.size ? `Add to analysis (${selected.size})` : "Add to analysis"; counter.textContent = `${selected.size} of ${state.candidates.length} selected`; const bulk = state.candidates.filter(item => item.format !== "Table candidate"); all.checked = bulk.length > 0 && bulk.every(item => selected.has(item.path)); all.indeterminate = selected.size > 0 && !all.checked; };
    for (const item of state.candidates) {
      const label = datasetNode("label", undefined, "dataset-file"), checkbox = document.createElement("input");
      checkbox.type = "checkbox"; checkbox.value = item.path; checkbox.checked = selected.has(item.path); checkbox.dataset.matrixPath = item.path;
      checkbox.addEventListener("change", () => { if (checkbox.checked) selected.add(item.path); else selected.delete(item.path); update(); });
      const text = datasetNode("span"); text.append(datasetNode("strong", item.name), datasetNode("small", item.format)); label.title = item.note || ""; label.append(checkbox, text); list.append(label);
    }
    search.addEventListener("input", () => { const query = search.value.trim().toLowerCase(); for (const label of list.children) label.hidden = !label.textContent.toLowerCase().includes(query); });
    all.addEventListener("change", () => { for (const item of state.candidates.filter(item => item.format !== "Table candidate")) { if (all.checked) selected.add(item.path); else selected.delete(item.path); } for (const input of list.querySelectorAll("input")) input.checked = selected.has(input.value); update(); });
    add.addEventListener("click", () => {
      const inputs = state.candidates.filter(item => selected.has(item.path)).map(item => ({sample_id: item.name, input_path: item.path}));
      if (!SampleInputs.add(inputs)) return;
      const study = state.source.studies.find(study => study.files.some(file => state.files.some(chosen => chosen.id === file.id)));
      if (study?.organism && !$("context-species").value) $("context-species").value = study.organism.slice(0, 120);
      $("dataset-status").textContent = `${selected.size} sample${selected.size === 1 ? "" : "s"} added. Review the sample settings and shared filters, then start QC.`;
      picker.hidden = true; reopen.hidden = false;
        $("sample-inputs").scrollIntoView({block: "start"}); $("setup-next").focus({preventScroll: true});
    });
    picker.append(list);
    if (state.candidates.some(item => item.format === "Table candidate")) picker.append(datasetNode("p", "Text tables need review: bulk selection leaves them unticked.", "hint"));
    const footer = datasetNode("div", undefined, "dataset-action-bar"); footer.append(counter, add); picker.append(footer); update();
    const metadata = $("dataset-metadata-options"); metadata.replaceChildren();
    for (const item of state.metadata) metadata.append(new Option(item.name, item.path));
  } else if (state.status === "ready") host.append(datasetNode("p", "No supported count matrices were found. Review the preparation notes or choose another download.", "hint"));
  if (!running && datasetCatalog) {
    const back = datasetNode("button", "Review repository files", "text-button"); back.type = "button";
    back.addEventListener("click", () => { $("dataset-results").hidden = false; $("dataset-results").scrollIntoView({block: "start"}); datasetStep("find"); }); host.append(back);
  }
  updateDatasetSelection();
}

async function pollDatasetDownload() {
  clearTimeout(datasetTimer);
  if (!datasetTransfer) return;
  const version = ++datasetPollVersion, identifier = datasetTransfer.id;
  const previousStatus = datasetTransfer.status;
  try {
    const transfer = await api(`/api/datasets/downloads/${identifier}`);
    if (version !== datasetPollVersion || datasetTransfer?.id !== identifier) return;
    datasetTransfer = transfer;
    renderDatasetTransfer(datasetTransfer);
    if (["queued", "downloading", "preparing"].includes(previousStatus) && !["queued", "downloading", "preparing"].includes(datasetTransfer.status)) await restoreDatasetDownloads();
  } catch (error) { if (version === datasetPollVersion && datasetTransfer?.id === identifier) $("dataset-status").textContent = `${error.message} Rechecking transfer status…`; }
  if (version === datasetPollVersion && datasetTransfer?.id === identifier && ["queued", "downloading", "preparing"].includes(datasetTransfer.status)) datasetTimer = setTimeout(pollDatasetDownload, 1500);
}

async function restoreDatasetDownloads() {
  try {
    const downloads = await api("/api/datasets/downloads"), select = $("dataset-saved");
    select.replaceChildren(new Option(downloads.length ? "Choose a saved download…" : "No saved downloads yet", ""));
    for (const state of downloads) select.append(new Option(`${state.accession} · ${state.status} · ${new Date(state.created_at).toLocaleDateString()}`, state.id));
    select.value = datasetTransfer?.id || "";
    select.onchange = async () => { if (select.value) { datasetTransfer = downloads.find(state => state.id === select.value); $("dataset-results").hidden = true; await pollDatasetDownload(); } };
    const active = downloads.find(state => ["queued", "downloading", "preparing"].includes(state.status));
    if (active && !datasetTransfer) { datasetTransfer = active; await pollDatasetDownload(); }
  } catch (error) { $("dataset-status").textContent = error.message; }
}

$("dataset-search").addEventListener("click", () => searchDataset($("dataset-accession").value));
$("dataset-accession").addEventListener("keydown", event => { if (event.key === "Enter") { event.preventDefault(); searchDataset(event.target.value); } });
$("dataset-back").addEventListener("click", () => { const previous = datasetHistory.pop(); if (!previous) return; datasetCatalog = previous; $("dataset-accession").value = previous.accession; $("dataset-back").hidden = !datasetHistory.length; renderDatasetCatalog(previous); datasetStep("find"); });
document.addEventListener("dataset-source-open", () => {
  if (!$("public-datasets").dataset.loaded) { $("public-datasets").dataset.loaded = "true"; restoreDatasetDownloads(); }
});
