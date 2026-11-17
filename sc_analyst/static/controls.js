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
  min_cells_per_gene: "Applied after cell filtering. A value of 1 removes genes undetected in every retained cell.",
};

function renderThresholdControls() {
  for (const [key, label] of Object.entries(qcFields)) {
    const container = document.createElement("div");
    container.className = "threshold-field";
    container.innerHTML = `<label for="${key}-mode">${label}</label><select id="${key}-mode" aria-label="${label} mode"><option value="off">Off · no filter</option><option value="value">Value · user specified</option>${key === "min_cells_per_gene" ? "" : '<option value="adaptive">Adaptive · per-sample MAD</option>'}</select><input id="${key}" type="number" min="${key === "min_cells_per_gene" ? 1 : 0}" ${key === "max_pct_mt" ? 'max="100"' : ""} step="${key.includes("genes") || key === "min_cells_per_gene" ? "1" : "any"}" aria-label="${label} value" placeholder="Disabled" disabled>`;
    const help = document.createElement("p");
    help.className = "hint"; help.textContent = qcHelp[key]; container.append(help);
    $("thresholds").append(container);
    $(key + "-mode").addEventListener("change", () => {
      const mode = $(key + "-mode").value;
      $(key).disabled = mode !== "value";
      $(key).required = mode === "value";
      $(key).placeholder = mode === "value" ? "Enter threshold" : mode === "adaptive" ? "Calculated per sample" : "Disabled";
    });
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
  return {thresholds, disabled, adaptive, mad_multiplier: Number($("mad-multiplier").value), mad_transform: $("mad-transform").value};
}

function fillThresholdSettings(request) {
  $("mad-multiplier").value = request.mad_multiplier ?? 5;
  $("mad-transform").value = request.mad_transform || "log1p";
  for (const key of Object.keys(qcFields)) {
    $(key).value = request.thresholds[key] ?? "";
    $(key + "-mode").value = request.adaptive?.includes(key) ? "adaptive" : request.thresholds[key] !== null && request.thresholds[key] !== undefined ? "value" : "off";
    $(key + "-mode").dispatchEvent(new Event("change"));
  }
}
