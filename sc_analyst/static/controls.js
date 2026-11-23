"use strict";

const qcFields = {
  min_genes: "Minimum genes / cell", max_genes: "Maximum genes / cell",
  min_counts: "Minimum counts / cell", max_counts: "Maximum counts / cell",
  max_pct_mt: "Maximum mitochondrial %", min_cells_per_gene: "Minimum cells / gene",
};
const qcHelp = {
  min_genes: "Detected genes below this bound fail the rule.",
  max_genes: "Detected genes above this bound fail; high gene counts alone do not prove doublets.",
  min_counts: "Total input counts below this bound fail the rule.",
  max_counts: "Total input counts above this bound fail the rule.",
  max_pct_mt: "Percentage of input counts assigned to mitochondrial genes; interpret with preparation and tissue context.",
  min_cells_per_gene: "Calculated across all retained cells from all samples, after cell filtering. A value of 1 removes genes undetected in every retained cell.",
};

function inputLabel(request) {
  return request.inputs?.length ? `${request.inputs.length} loaded sample${request.inputs.length === 1 ? "" : "s"}` : request.input_path.replaceAll("\\", "/").split("/").filter(Boolean).at(-1) || "Local analysis";
}

function renderThresholdControls() {
  for (const [key, label] of Object.entries(qcFields)) {
    const container = document.createElement("div");
    container.className = "threshold-field";
    container.innerHTML = `<label for="${key}-mode">${label}</label><select id="${key}-mode" aria-label="${label} mode"><option value="off">Off · no filter</option><option value="value">Value · shared threshold</option>${key === "min_cells_per_gene" ? "" : '<option value="adaptive">Adaptive · MAD</option>'}</select><input id="${key}" type="number" min="${key === "min_cells_per_gene" ? 1 : 0}" ${key === "max_pct_mt" ? 'max="100"' : ""} step="${key.includes("genes") || key === "min_cells_per_gene" ? "1" : "any"}" aria-label="${label} value" placeholder="Disabled" disabled>`;
    const help = document.createElement("p");
    help.className = "hint"; help.textContent = qcHelp[key]; container.append(help);
    $("thresholds").append(container);
    $(key + "-mode").addEventListener("change", () => {
      const mode = $(key + "-mode").value;
      $(key).disabled = mode !== "value";
      $(key).required = mode === "value";
      $(key).placeholder = mode === "value" ? "Enter threshold" : mode === "adaptive" ? "Calculated from MAD reference" : "Disabled";
    });
  }
  const doublets = $("doublet-settings");
  if (doublets) {
    doublets.innerHTML = '<h3>Optional doublet analysis</h3><div class="fields"><label>Doublets<select id="doublet-mode"><option value="off">Off · no extra analysis</option><option value="score">Score only · retain predicted doublets</option><option value="remove">Remove predicted doublets</option></select></label><label>Capture / library metadata column<input id="doublet-batch" value="sample" maxlength="200" required></label><label>Expected doublet rate (fraction)<input id="doublet-rate" type="number" value="0.05" min="0.0001" max="0.9999" step="any" required></label><label>Score threshold (optional)<input id="doublet-threshold" type="number" min="0.0001" max="0.9999" step="any" placeholder="Automatic · inspect distributions"></label></div><p class="hint">Scrublet adds computation time and pauses for review after scoring. Group independent capture libraries separately; use sample only when it identifies a capture library, rather than a condition or donor pooled across libraries. The expected rate is an editable assumption, not a measured rate. Unassessed cells remain retained by this rule.</p>';
    $("doublet-mode").addEventListener("change", () => {
      for (const id of ["doublet-batch", "doublet-rate", "doublet-threshold"]) $(id).disabled = $("doublet-mode").value === "off";
    });
    $("doublet-mode").dispatchEvent(new Event("change"));
  }
}

function thresholdSettings() {
  const thresholds = {}, disabled = [], adaptive = [];
  for (const key of Object.keys(qcFields)) {
    const mode = $(key + "-mode").value;
    if (mode === "value" && !$(key).value.trim()) throw new Error("Enter a value for " + qcFields[key] + ".");
    thresholds[key] = mode === "value" ? Number($(key).value) : null;
    if (mode === "off") disabled.push(key);
    if (mode === "adaptive") adaptive.push(key);
  }
  const doublets = {mode: $("doublet-mode")?.value || "off", batch_key: $("doublet-batch")?.value.trim() || "sample", expected_rate: Number($("doublet-rate")?.value || 0.05), threshold: $("doublet-threshold")?.value.trim() ? Number($("doublet-threshold").value) : null};
  return {thresholds, disabled, adaptive, mad_multiplier: Number($("mad-multiplier").value), mad_transform: $("mad-transform").value, mad_scope: $("mad-scope")?.value || "per_sample", doublets};
}

function fillThresholdSettings(request) {
  const doublets = request.doublets || {};
  if ($("doublet-mode")) {
    $("doublet-mode").value = doublets.mode || "off";
    $("doublet-batch").value = doublets.batch_key || "sample";
    $("doublet-rate").value = doublets.expected_rate ?? 0.05;
    $("doublet-threshold").value = doublets.threshold ?? "";
    $("doublet-mode").dispatchEvent(new Event("change"));
  }
  $("mad-multiplier").value = request.mad_multiplier ?? 5;
  $("mad-transform").value = request.mad_transform || "log1p";
  if ($("mad-scope")) $("mad-scope").value = request.mad_scope || "per_sample";
  for (const key of Object.keys(qcFields)) {
    $(key).value = request.thresholds[key] ?? "";
    $(key + "-mode").value = request.adaptive?.includes(key) ? "adaptive" : request.thresholds[key] !== null && request.thresholds[key] !== undefined ? "value" : "off";
    $(key + "-mode").dispatchEvent(new Event("change"));
  }
}
