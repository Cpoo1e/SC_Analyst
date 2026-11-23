"use strict";

let datasetCatalog = null;
let datasetTransfer = null;
let datasetTimer = null;
let datasetSearching = false;
let datasetPollVersion = 0;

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

async function searchDataset(accession) {
  if (datasetSearching) return;
  datasetSearching = true;
  $("dataset-search").disabled = true;
  datasetCatalog = null;
  $("dataset-results").replaceChildren();
  $("dataset-status").textContent = "Checking public repository records…";
  try {
    const catalog = await api(`/api/datasets/lookup?accession=${encodeURIComponent(accession.trim())}`);
    datasetCatalog = catalog;
    renderDatasetCatalog(catalog);
    $("dataset-status").textContent = catalog.studies.length ? "Choose the files you need. No files have been downloaded yet." : "No matching public record was found. Check the accession and repository status below.";
  } catch (error) { $("dataset-status").textContent = error.message; }
  finally { datasetSearching = false; $("dataset-search").disabled = false; }
}

function renderDatasetCatalog(catalog) {
  const host = $("dataset-results");
  host.replaceChildren();
  const checked = datasetNode("ul", undefined, "dataset-checks hint");
  for (const item of catalog.checked) checked.append(datasetNode("li", `${item.source} · ${item.accession}: ${item.status}`));
  host.append(checked);
  for (const study of catalog.studies) {
    const section = datasetNode("section", undefined, "dataset-study");
    const title = datasetNode("h3", study.title);
    const link = datasetNode("a", `${study.source} · ${study.accession}`);
    link.href = study.url;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    section.append(title, link);
    if (study.organism) section.append(datasetNode("p", study.organism, "hint"));
    if (study.description) {
      const description = datasetNode("details");
      description.append(datasetNode("summary", "Study description"), datasetNode("p", study.description, "hint"));
      section.append(description);
    }
    for (const warning of study.warnings) section.append(datasetNode("p", warning, "warning"));
    if (!study.files.length) section.append(datasetNode("p", "No supported supplementary file listing on this record. Try a sample or linked record below; raw sequencing reads cannot be imported as counts.", "hint"));
    const list = datasetNode("div", undefined, "dataset-files");
    for (const file of study.files) {
      const label = datasetNode("label", undefined, "dataset-file");
      const input = document.createElement("input");
      input.type = "checkbox";
      input.value = file.id;
      input.disabled = !file.selectable;
      input.addEventListener("change", updateDatasetSelection);
      const text = datasetNode("span");
      text.append(datasetNode("strong", file.name), datasetNode("small", `${datasetSize(file.size)} · ${file.kind}`));
      label.append(input, text);
      list.append(label);
    }
    section.append(list);
    if (study.related.length) {
      const label = datasetNode("label", "Samples and linked records");
      const select = document.createElement("select");
      select.append(new Option(`Choose a record (${study.related.length})`, ""));
      for (const accession of study.related) select.append(new Option(accession, accession));
      select.addEventListener("change", () => { if (select.value) { $("dataset-accession").value = select.value; searchDataset(select.value); } });
      label.append(select);
      section.append(label);
    }
    host.append(section);
  }
  if (catalog.studies.some(study => study.files.some(file => file.selectable))) {
    host.append(datasetNode("p", "For MTX, select the matrix, barcodes and features/genes files together, or their archive. Files are not assumed to be raw counts. Separate matrices stay separate; samples are not merged.", "hint"));
    const action = datasetNode("button", "Download selected files", "primary");
    action.id = "dataset-download";
    action.type = "button";
    action.disabled = true;
    action.addEventListener("click", startDatasetDownload);
    host.append(action);
  }
}

function updateDatasetSelection() {
  const button = $("dataset-download");
  if (!button) return;
  const selectedFiles = new Set([...$("dataset-results").querySelectorAll("input:checked")].map(input => input.value));
  const active = datasetTransfer && ["queued", "downloading", "preparing"].includes(datasetTransfer.status);
  button.disabled = !selectedFiles.size || Boolean(active);
  button.textContent = selectedFiles.size ? `Download ${selectedFiles.size} selected file${selectedFiles.size === 1 ? "" : "s"}` : "Download selected files";
}

async function startDatasetDownload() {
  const fileIds = [...new Set([...$("dataset-results").querySelectorAll("input:checked")].map(input => input.value))];
  $("dataset-download").disabled = true;
  try {
    datasetTransfer = await api("/api/datasets/downloads", {catalog_id: datasetCatalog.id, file_ids: fileIds});
    renderDatasetTransfer(datasetTransfer);
    await pollDatasetDownload();
  } catch (error) { $("dataset-status").textContent = error.message; }
  finally { updateDatasetSelection(); }
}

function renderDatasetTransfer(state) {
  const host = $("dataset-downloads");
  host.replaceChildren();
  const heading = datasetNode("h3", `${state.accession} · ${state.status}`);
  host.append(heading);
  const bytes = state.files.reduce((sum, file) => sum + file.downloaded_bytes, 0);
  const known = state.files.every(file => file.size !== null && file.size !== undefined);
  const total = known ? state.files.reduce((sum, file) => sum + file.size, 0) : null;
  host.append(datasetNode("p", `${datasetSize(bytes)} downloaded${total !== null ? ` of ${datasetSize(total)}` : " · total size unknown"}${state.current_file ? ` · ${state.current_file}` : ""}`, "hint"));
  if (state.status === "preparing") host.append(datasetNode("p", "Unpacking files and finding matrices. Large archives can take time.", "hint"));
  if (state.error) host.append(datasetNode("p", state.error, "warning"));
  for (const warning of state.warnings) host.append(datasetNode("p", warning, "warning"));
  if (["queued", "downloading", "preparing"].includes(state.status)) {
    const cancel = datasetNode("button", "Cancel download");
    cancel.type = "button";
    cancel.addEventListener("click", async () => {
      cancel.disabled = true;
      try { await api(`/api/datasets/downloads/${state.id}/cancel`, {}); $("dataset-status").textContent = "Cancellation requested; waiting for the current network read or archive block."; }
      catch (error) { $("dataset-status").textContent = error.message; cancel.disabled = false; }
    });
    host.append(cancel);
  }
  if (state.status === "ready" && state.candidates.length) {
    const label = datasetNode("label", "Choose the count matrix to load");
    const matrix = document.createElement("select");
    matrix.id = "dataset-matrix";
    matrix.append(new Option("Select a matrix…", ""));
    for (const item of state.candidates) matrix.append(new Option(`${item.name} · ${item.format}`, item.path));
    const note = datasetNode("p", "Choose a candidate and confirm that it contains raw counts.", "hint");
    matrix.addEventListener("change", () => {
      note.textContent = state.candidates.find(item => item.path === matrix.value)?.note || "Choose a candidate and confirm that it contains raw counts.";
      use.disabled = !matrix.value;
    });
    label.append(matrix);
    host.append(label, note);
    const metadataLabel = datasetNode("label", "Cell metadata (optional)");
    const metadata = document.createElement("select");
    metadata.id = "dataset-metadata";
    metadata.append(new Option("None", ""));
    for (const item of state.metadata) metadata.append(new Option(item.name, item.path));
    metadataLabel.append(metadata);
    host.append(metadataLabel, datasetNode("p", "Metadata needs unique cell_id rows and a sample column matching this matrix. Repository SDRF/annotation tables are not automatically mapped to cells.", "hint"));
    const use = datasetNode("button", "Use selected matrix", "primary");
    use.type = "button";
    use.disabled = true;
    use.addEventListener("click", () => {
      SampleInputs.fill({});
      $("input-path").value = matrix.value;
      $("metadata-path").value = metadata.value;
      $("counts-layer").value = "";
      const study = state.source.studies.find(study => study.files.some(file => state.files.some(selected => selected.id === file.id)));
      if (study?.organism && !$("context-species").value) $("context-species").value = study.organism.slice(0, 120);
      $("dataset-status").textContent = "Matrix selected. Review input options, raw-count layer and QC settings below, then choose Start QC. No analysis has started.";
      $("input-path").focus();
    });
    host.append(use);
    const multiple = datasetNode("details", undefined, "dataset-multiple");
    multiple.open = state.candidates.length > 1;
    multiple.append(datasetNode("summary", "Load multiple samples"));
    multiple.append(datasetNode("p", "Select one count matrix per sample. Review sample IDs, capture/library IDs and optional metadata in the sample list. Table candidates may be metadata or custom expression tables; select them only after checking their contents.", "hint"));
    const all = document.createElement("button"); all.type = "button"; all.textContent = "Select all matrix files";
    const list = datasetNode("div", undefined, "dataset-files");
    const add = datasetNode("button", "Add selected samples", "primary"); add.type = "button"; add.disabled = true;
    for (const item of state.candidates) {
      const label = datasetNode("label", undefined, "dataset-file");
      const checkbox = document.createElement("input"); checkbox.type = "checkbox"; checkbox.value = item.path;
      checkbox.dataset.matrixFormat = item.format;
      checkbox.addEventListener("change", () => { add.disabled = !list.querySelector("input:checked"); });
      label.append(checkbox, datasetNode("span", `${item.name} · ${item.format}`)); list.append(label);
    }
    all.addEventListener("click", () => {
      for (const checkbox of list.querySelectorAll("input")) checkbox.checked = checkbox.dataset.matrixFormat !== "Table candidate";
      add.disabled = !list.querySelector("input:checked");
    });
    add.addEventListener("click", () => {
      const selected = new Set([...list.querySelectorAll("input:checked")].map(input => input.value));
      SampleInputs.add(state.candidates.filter(item => selected.has(item.path)).map(item => ({sample_id: item.name, input_path: item.path})));
      $("dataset-status").textContent = `${selected.size} sample matrices added. Review their IDs and capture/library assignments before starting QC.`;
    });
    multiple.append(all, list, add); host.append(multiple);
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
    const downloads = await api("/api/datasets/downloads");
    if (!downloads.length) return;
    const active = downloads.find(state => ["queued", "downloading", "preparing"].includes(state.status));
    const select = document.createElement("select");
    select.id = "dataset-saved";
    select.setAttribute("aria-label", "Saved public downloads");
    select.append(new Option("Saved public downloads…", ""));
    for (const state of downloads) select.append(new Option(`${state.accession} · ${state.status} · ${new Date(state.created_at).toLocaleDateString()}`, state.id));
    select.addEventListener("change", async () => {
      if (!select.value) return;
      datasetTransfer = downloads.find(state => state.id === select.value);
      await pollDatasetDownload();
    });
    $("dataset-saved")?.remove();
    $("dataset-downloads").before(select);
    if (active) { datasetTransfer = active; await pollDatasetDownload(); }
  } catch (error) { $("dataset-status").textContent = error.message; }
}

$("dataset-search").addEventListener("click", () => searchDataset($("dataset-accession").value));
$("dataset-accession").addEventListener("keydown", event => { if (event.key === "Enter") { event.preventDefault(); searchDataset(event.target.value); } });
$("public-datasets").addEventListener("toggle", () => {
  if ($("public-datasets").open && !$("public-datasets").dataset.loaded) {
    $("public-datasets").dataset.loaded = "true";
    restoreDatasetDownloads();
  }
});
