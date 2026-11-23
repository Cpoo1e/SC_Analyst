"use strict";

const SampleInputs = (() => {
  const el = id => document.getElementById(id);
  let serial = 0;

  function updateMode(changeCapture = false) {
    const multiple = el("input-mode").value === "multiple";
    el("single-input-source").hidden = multiple;
    el("sample-inputs").hidden = !multiple;
    el("input-path").required = !multiple;
    el("input-path").disabled = multiple;
    for (const id of ["metadata-path", "counts-layer"]) {
      el(id).disabled = multiple;
      el(id).closest("label").hidden = multiple;
    }
    for (const input of el("sample-input-list").querySelectorAll("input")) input.disabled = !multiple;
    if (multiple && changeCapture && el("doublet-batch")?.value === "sample") el("doublet-batch").value = "capture";
    if (!multiple && changeCapture && el("doublet-batch")?.value === "capture") el("doublet-batch").value = "sample";
    if (multiple && !el("sample-input-list").children.length) addRow();
  }

  function addRow(entry = {}) {
    const fieldset = document.createElement("fieldset");
    fieldset.className = "sample-input-row";
    fieldset.innerHTML = '<legend>Sample</legend><div class="sample-input-main"></div><details><summary>Sample metadata & input options</summary><div class="fields sample-input-extra"></div></details>';
    const prefix = "sample-input-" + ++serial;
    const fields = [
      ["sample_id", "Sample ID", true, "sample_" + serial],
      ["input_path", "Count matrix or 10x folder", true, "Path inside local data or public/…"],
      ["capture_id", "Capture / library ID", true, "Independent capture identifier"],
      ["donor", "Donor (optional)", false, "Supplied donor ID"],
      ["condition", "Condition (optional)", false, "Supplied condition"],
      ["metadata_path", "Cell metadata (optional)", false, "CSV/TSV matched to original cell IDs"],
      ["counts_layer", "AnnData counts layer (optional)", false, "Blank uses X"],
    ];
    for (const [key, text, required, placeholder] of fields) {
      const label = document.createElement("label");
      label.textContent = text;
      const input = document.createElement("input");
      input.id = prefix + "-" + key;
      input.dataset.field = key;
      input.required = required;
      input.placeholder = placeholder;
      input.value = entry[key] || "";
      if (["sample_id", "capture_id", "donor", "condition"].includes(key)) input.maxLength = 200;
      label.append(input);
      if (key === "input_path" || key === "metadata_path") {
        const group = document.createElement("div"); group.className = "input-group";
        group.append(input);
        const button = document.createElement("button"); button.type = "button"; button.textContent = "Browse";
        button.addEventListener("click", () => browse("", input).catch(error => message(error.message)));
        group.append(button); label.append(group);
      }
      fieldset.querySelector(required ? ".sample-input-main" : ".sample-input-extra").append(label);
    }
    const name = fieldset.querySelector('[data-field="sample_id"]');
    const capture = fieldset.querySelector('[data-field="capture_id"]');
    if (!name.value) name.value = "sample_" + serial;
    if (!capture.value) capture.value = name.value;
    let previous = name.value;
    name.addEventListener("input", () => { if (capture.value === previous) capture.value = name.value; previous = name.value; });
    const remove = document.createElement("button"); remove.type = "button"; remove.className = "text-button";
    remove.textContent = "Remove sample";
    remove.addEventListener("click", () => fieldset.remove());
    fieldset.append(remove);
    el("sample-input-list").append(fieldset);
    return fieldset;
  }

  function add(entries) {
    el("input-mode").value = "multiple";
    for (const row of [...el("sample-input-list").children]) {
      if (!row.querySelector('[data-field="input_path"]').value.trim()) row.remove();
    }
    const existing = new Set([...el("sample-input-list").querySelectorAll('[data-field="sample_id"]')].map(input => input.value));
    for (const entry of entries) {
      const base = entry.sample_id.slice(0, 180);
      let name = base, number = 2;
      while (existing.has(name)) name = `${base}_${number++}`;
      existing.add(name);
      addRow({...entry, sample_id: name, capture_id: entry.capture_id || name});
    }
    updateMode(true);
    el("sample-inputs").scrollIntoView({block: "start"});
  }

  function collect() {
    if (el("input-mode").value !== "multiple") return [];
    const rows = [...el("sample-input-list").children].map(row => Object.fromEntries([...row.querySelectorAll("input[data-field]")].map(input => [input.dataset.field, input.value.trim() || null])));
    if (!rows.length) throw new Error("Add at least one sample matrix.");
    if (rows.some(row => !row.sample_id || !row.input_path || !row.capture_id)) throw new Error("Every sample needs a sample ID, matrix path and capture/library ID.");
    if (new Set(rows.map(row => row.sample_id)).size !== rows.length) throw new Error("Sample IDs must be unique.");
    return rows;
  }

  function fill(request) {
    el("sample-input-list").replaceChildren();
    serial = 0;
    el("input-mode").value = request.inputs?.length ? "multiple" : "single";
    for (const entry of request.inputs || []) addRow(entry);
    if (!request.input_path && !request.inputs?.length && el("doublet-batch")?.value === "capture") el("doublet-batch").value = "sample";
    updateMode();
  }

  el("input-mode").addEventListener("change", () => updateMode(true));
  el("add-sample-input").addEventListener("click", () => addRow());
  updateMode();
  return {add, collect, fill};
})();
