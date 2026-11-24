"use strict";

const SampleInputs = (() => {
  const el = id => document.getElementById(id);
  const fields = {sample_id: "sample-id", capture_id: "sample-capture", donor: "sample-donor", condition: "sample-condition", input_path: "input-path", metadata_path: "metadata-path", counts_layer: "counts-layer"};
  const rules = Object.keys(qcFields).filter(rule => rule !== "min_cells_per_gene");
  let entries = [], active = null, serial = 0, legacyOverrides = {}, source = "local";

  function saveEditor() {
    const entry = entries.find(item => item.key === active);
    if (!entry) return;
    const previous = entry.sample_id;
    for (const [field, id] of Object.entries(fields)) entry[field] = el(id).value.trim();
    if (entry.capture_id === previous && entry.sample_id !== previous) entry.capture_id = entry.sample_id;
    if (entries.filter(item => item.selected).length === 1) entry.preserve = el("preserve-sample-labels").checked;
    entry.draft = {rule: el("sample-exception-rule").value, mode: el("sample-exception-mode").value, value: el("sample-exception-value").value};
  }

  function renderList() {
    const list = el("sample-input-list"), scroll = list.scrollTop;
    const query = el("sample-input-search").value.trim().toLowerCase();
    list.replaceChildren();
    for (const entry of entries) {
      if (query && !`${entry.sample_id} ${entry.input_path} ${entry.donor} ${entry.condition}`.toLowerCase().includes(query)) continue;
      const label = document.createElement("label"); label.className = "sample-choice"; label.title = entry.input_path;
      const checkbox = document.createElement("input"); checkbox.type = "checkbox"; checkbox.checked = entry.selected;
      checkbox.dataset.sampleKey = entry.key;
      checkbox.addEventListener("change", () => { saveEditor(); entry.selected = checkbox.checked; render(); });
      const text = document.createElement("span"), name = document.createElement("strong"), detail = document.createElement("small");
      name.textContent = entry.input_path ? entry.sample_id : "New matrix";
      detail.textContent = entry.input_path || "Choose a count matrix or 10x folder";
      text.append(name, detail);
      const status = document.createElement("span"); status.className = "sample-rule-status";
      const count = Object.keys(entry.overrides).length;
      status.textContent = entry.preserve ? "Matrix labels" : count ? `${count} exception${count === 1 ? "" : "s"}` : "Shared filters";
      label.append(checkbox, text, status); list.append(label);
    }
    if (!list.children.length) { const note = document.createElement("p"); note.className = "hint"; note.textContent = "No samples match your search."; list.append(note); }
    list.scrollTop = scroll;
    const chosen = entries.filter(entry => entry.selected);
    el("sample-input-count").textContent = entries.some(entry => entry.input_path) ? `${chosen.length} of ${entries.length} selected` : "Choose a matrix to start";
    el("sample-select-all").checked = chosen.length === entries.length && entries.length > 0;
    el("sample-select-all").indeterminate = chosen.length > 0 && chosen.length < entries.length;
    el("sample-edit-select").replaceChildren();
    for (const entry of chosen) el("sample-edit-select").add(new Option(entry.input_path ? entry.sample_id : "New matrix", entry.key));
    el("sample-edit-select").value = active || "";
    el("sample-edit-select").disabled = !chosen.length;
  }

  function renderEditor() {
    const entry = entries.find(item => item.key === active), chosen = entries.filter(item => item.selected);
    const preserve = Boolean(entry?.preserve && chosen.length === 1);
    el("sample-editor").disabled = !entry || !entry.selected;
    el("sample-editor-empty").hidden = chosen.length > 0;
    el("sample-editor-fields").hidden = chosen.length === 0;
    el("preserve-labels-option").hidden = chosen.length !== 1 || !entry?.input_path;
    el("preserve-sample-labels").checked = preserve;
    el("assigned-sample-fields").hidden = preserve;
    el("named-sample-metadata").hidden = preserve;
    el("sample-id").required = el("sample-capture").required = !preserve && chosen.length > 0;
    if (el("sample-editor").dataset.sampleKey !== active) {
      el("sample-editor").dataset.sampleKey = active;
      el("sample-exceptions").open = true;
      el("sample-metadata-options").open = false;
    }
    el("sample-exception-controls").disabled = preserve || !entry?.input_path;
    el("sample-override-note").textContent = !entry?.input_path ? "Choose count data in File, sample & metadata below to begin." : preserve ? "This matrix keeps its existing sample labels. Use shared filters below, or edit individual sample exceptions after QC metrics. To assign one sample ID here, change the label option in File, sample & metadata." : "Choose a metric and click Add to override the shared QC rule for this sample.";
    for (const [field, id] of Object.entries(fields)) el(id).value = entry?.[field] || "";
    const draft = entry?.draft || {rule: rules[0], mode: "value", value: ""};
    el("sample-exception-rule").value = draft.rule;
    el("sample-exception-mode").value = draft.mode;
    el("sample-exception-value").value = draft.value;
    updateDraftControls(); renderExceptions();
  }

  function updateDraftControls() {
    const input = el("sample-exception-value"), rule = el("sample-exception-rule").value;
    const numeric = el("sample-exception-mode").value === "value";
    el("sample-exception-value-label").hidden = !numeric;
    input.disabled = !numeric;
    input.required = numeric;
    input.step = rule.includes("genes") ? "1" : "any";
    input.max = rule === "max_pct_mt" ? "100" : "";
    input.setAttribute("aria-label", (qcFields[rule] || "Exception") + " value");
  }

  function renderExceptions() {
    const entry = entries.find(item => item.key === active), list = el("sample-added-exceptions");
    const preserve = entry?.preserve && entries.filter(item => item.selected).length === 1;
    const groups = preserve ? Object.entries(legacyOverrides) : entry ? [[entry.sample_id, entry.overrides]] : [];
    list.replaceChildren();
    for (const [sample, overrides] of groups) for (const [rule, value] of Object.entries(overrides)) {
      const row = document.createElement("li"), text = document.createElement("span"), title = document.createElement("strong"), detail = document.createElement("small");
      title.textContent = qcFields[rule] || rule;
      detail.textContent = (preserve ? sample + " · " : "") + (value === null ? "Off for this sample" : value === "adaptive" ? "MAD within this sample" : `${rule.startsWith("min_") ? "≥" : "≤"} ${value}${rule === "max_pct_mt" ? "%" : ""}`);
      text.append(title, detail); row.append(text);
      if (!preserve) {
        const remove = document.createElement("button"); remove.type = "button"; remove.className = "text-button"; remove.textContent = "Remove";
        remove.setAttribute("aria-label", `Remove ${qcFields[rule]} exception for ${sample}`);
        remove.addEventListener("click", () => { delete entry.overrides[rule]; renderExceptions(); renderList(); }); row.append(remove);
      }
      list.append(row);
    }
    if (!list.children.length) { const empty = document.createElement("li"); empty.className = "hint"; empty.textContent = "No exceptions added. Shared QC rules apply."; list.append(empty); }
    el("reset-sample-exceptions").hidden = preserve || !entry || !Object.keys(entry.overrides).length;
  }

  function addException() {
    const entry = entries.find(item => item.key === active);
    if (!entry?.selected || !entry.input_path || entry.preserve && entries.filter(item => item.selected).length === 1) return;
    const rule = el("sample-exception-rule").value, mode = el("sample-exception-mode").value, input = el("sample-exception-value");
    if (!rules.includes(rule) || !["value", "adaptive", "off"].includes(mode)) return;
    if (mode === "value" && (!input.value.trim() || !Number.isFinite(Number(input.value)) || !input.reportValidity())) return;
    entry.overrides[rule] = mode === "off" ? null : mode === "adaptive" ? "adaptive" : Number(input.value);
    saveEditor(); renderExceptions(); renderList();
  }

  function render() {
    const chosen = entries.filter(entry => entry.selected);
    if (chosen.length > 1) for (const entry of chosen) entry.preserve = false;
    if (!chosen.some(entry => entry.key === active)) active = chosen[0]?.key || null;
    renderList(); renderEditor();
    const empty = !entries.some(entry => entry.input_path) && entries.length <= 1;
    el("choose-local-data").hidden = !empty;
    el("sample-inputs").classList.toggle("sample-inputs-empty", empty);
    for (const id of ["sample-list-tools", "sample-input-list", "sample-editor-heading"]) el(id).hidden = empty;
    el("sample-inputs").hidden = source === "public" && !entries.some(entry => entry.input_path);
  }

  function add(items) {
    saveEditor();
    entries = entries.filter(entry => entry.input_path);
    let first = null;
    for (const item of items) {
      const existing = entries.find(entry => entry.input_path === item.input_path);
      if (existing) { existing.selected = true; first ||= existing.key; continue; }
      const base = (item.sample_id || "sample_" + (serial + 1)).slice(0, 180);
      let name = base, suffix = 2;
      while (entries.some(entry => entry.sample_id === name)) name = `${base}_${suffix++}`;
      const entry = {key: String(++serial), selected: true, preserve: true, capture_id: item.capture_id || name, donor: "", condition: "", metadata_path: "", counts_layer: "", ...item, sample_id: name, overrides: {}};
      entries.push(entry); first ||= entry.key;
    }
    active = first || active;
    if (entries.filter(entry => entry.selected).length > 1 && el("doublet-batch")?.value === "sample") el("doublet-batch").value = "capture";
    render();
  }

  function settings() {
    saveEditor();
    const chosen = entries.filter(entry => entry.selected);
    if (!chosen.length) throw new Error("Select at least one sample matrix.");
    if (chosen.some(entry => !entry.input_path)) throw new Error("Choose a count matrix or 10x folder for every selected sample.");
    const single = chosen.length === 1 && chosen[0].preserve;
    if (single) return {input_path: chosen[0].input_path, inputs: [], metadata_path: chosen[0].metadata_path || null, counts_layer: chosen[0].counts_layer || null, sample_overrides: structuredClone(legacyOverrides)};
    if (chosen.some(entry => !entry.sample_id || !entry.capture_id)) throw new Error("Every selected sample needs a sample ID and capture/library ID.");
    if (new Set(chosen.map(entry => entry.sample_id)).size !== chosen.length) throw new Error("Selected sample IDs must be unique.");
    for (const entry of chosen) for (const [rule, value] of Object.entries(entry.overrides)) if (typeof value === "number" && (!Number.isFinite(value) || value < 0 || rule === "max_pct_mt" && value > 100 || rule.includes("genes") && !Number.isInteger(value))) throw new Error(`Enter a valid ${qcFields[rule].toLowerCase()} for ${entry.sample_id}.`);
    const inputs = chosen.map(entry => Object.fromEntries(Object.keys(fields).map(field => [field, entry[field] || null])));
    const sample_overrides = Object.fromEntries(chosen.filter(entry => Object.keys(entry.overrides).length).map(entry => [entry.sample_id, structuredClone(entry.overrides)]));
    return {input_path: "", inputs, metadata_path: null, counts_layer: null, sample_overrides};
  }

  function fill(request) {
    serial = 0;
    legacyOverrides = structuredClone(request.sample_overrides || {});
    const items = request.inputs?.length ? request.inputs : [{sample_id: "sample_1", capture_id: "sample_1", input_path: request.input_path || "", metadata_path: request.metadata_path || "", counts_layer: request.counts_layer || ""}];
    entries = items.map(item => ({donor: "", condition: "", metadata_path: "", counts_layer: "", ...item, key: String(++serial), selected: true, preserve: !request.inputs?.length, overrides: structuredClone(request.sample_overrides?.[item.sample_id] || {})}));
    active = entries[0].key;
    el("sample-editor").dataset.sampleKey = "";
    render();
  }

  function showSource(next) {
    saveEditor(); source = next;
    for (const name of ["local", "public"]) { el("source-" + name).setAttribute("aria-selected", String(name === source)); el("source-" + name).tabIndex = name === source ? 0 : -1; }
    el("local-data-source").hidden = source !== "local";
    el("public-datasets").hidden = source !== "public";
    render();
    if (source === "public") document.dispatchEvent(new Event("dataset-source-open"));
  }

  for (const [field, id] of Object.entries(fields)) el(id).addEventListener("input", () => { saveEditor(); if (field === "sample_id") el("sample-capture").value = entries.find(entry => entry.key === active)?.capture_id || ""; if (field === "input_path") render(); else renderList(); });
  el("preserve-sample-labels").addEventListener("change", () => {
    const entry = entries.find(item => item.key === active);
    if (el("preserve-sample-labels").checked && entry && (Object.keys(entry.overrides).length || entry.donor || entry.condition)) {
      el("preserve-sample-labels").checked = false;
      message("Clear this sample's QC exceptions and assigned donor/condition fields before switching to embedded sample labels.");
      return;
    }
    saveEditor(); render();
  });
  el("sample-edit-select").addEventListener("change", () => { saveEditor(); active = el("sample-edit-select").value; renderEditor(); });
  el("sample-input-search").addEventListener("input", renderList);
  el("sample-select-all").addEventListener("change", () => { saveEditor(); for (const entry of entries) entry.selected = el("sample-select-all").checked; render(); });
  el("add-sample-input").addEventListener("click", () => { saveEditor(); const entry = {key: String(++serial), selected: true, preserve: !entries.some(entry => entry.input_path), sample_id: "sample_" + serial, capture_id: "sample_" + serial, input_path: "", metadata_path: "", counts_layer: "", donor: "", condition: "", overrides: {}}; entries.push(entry); if (!entry.preserve && el("doublet-batch")?.value === "sample") el("doublet-batch").value = "capture"; active = entry.key; render(); el("sample-metadata-options").open = true; el("input-path").focus(); });
  el("remove-sample-input").addEventListener("click", () => { entries = entries.filter(entry => entry.key !== active); active = null; if (!entries.length) fill({}); else render(); });
  el("reset-sample-exceptions").addEventListener("click", () => { const entry = entries.find(entry => entry.key === active); if (entry) entry.overrides = {}; renderExceptions(); renderList(); });
  for (const name of ["local", "public"]) {
    el("source-" + name).addEventListener("click", () => showSource(name));
    el("source-" + name).addEventListener("keydown", event => { if (["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) { event.preventDefault(); const next = event.key === "Home" ? "local" : event.key === "End" ? "public" : source === "local" ? "public" : "local"; showSource(next); el("source-" + next).focus(); } });
  }
  for (const rule of rules) el("sample-exception-rule").add(new Option(qcFields[rule], rule));
  el("sample-exception-rule").addEventListener("change", () => { el("sample-exception-value").value = ""; saveEditor(); updateDraftControls(); });
  el("sample-exception-mode").addEventListener("change", () => { saveEditor(); updateDraftControls(); });
  el("sample-exception-value").addEventListener("input", saveEditor);
  el("sample-exception-draft").addEventListener("submit", event => { event.preventDefault(); addException(); });
  for (const id of Object.values(fields)) el(id).addEventListener("invalid", () => { el("sample-metadata-options").open = true; });
  fill({});
  return {add, fill, settings};
})();
