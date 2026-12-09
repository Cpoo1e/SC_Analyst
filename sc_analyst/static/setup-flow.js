"use strict";

const SetupFlow = (() => {
  const el = id => document.getElementById(id);
  let step = 0;

  function show(index, focus = true) {
    step = index;
    for (let value = 0; value < 3; value++) {
      el("setup-step-" + value).setAttribute("aria-current", value === step ? "step" : "false");
      el(["setup-data", "setup-options", "setup-review"][value]).hidden = value !== step;
    }
    el("setup-back").hidden = step === 0;
    el("setup-next").hidden = step === 2;
    el("run-button").hidden = step !== 2;
    el("setup-next").textContent = step === 0 ? "Continue to QC options" : "Review setup";
    el("setup-position").textContent = `Step ${step + 1} of 3`;
    if (focus) {
      el(["data-step-title", "options-step-title", "review-step-title"][step]).focus({preventScroll: true});
      el("setup-card").scrollIntoView({block: "start"});
    }
  }

  function validate(through = 1) {
    try { SampleInputs.settings(); }
    catch (error) { show(0); message(error.message); el("message").scrollIntoView({block: "center"}); return false; }
    for (const field of el("setup").elements) {
      const panel = field.closest("[data-setup-panel]");
      if (!panel || Number(panel.dataset.setupPanel) > through || !field.willValidate || field.checkValidity()) continue;
      show(Number(panel.dataset.setupPanel));
      for (let parent = field.parentElement; parent && parent !== panel; parent = parent.parentElement) if (parent.tagName === "DETAILS") parent.open = true;
      field.reportValidity();
      return false;
    }
    return true;
  }

  function summarize() {
    const request = requestFromForm(), inputs = request.inputs;
    el("review-input").textContent = inputs.length ? `${inputs.length} selected sample matrices · ${inputs.slice(0, 3).map(input => input.sample_id).join(", ")}${inputs.length > 3 ? ` and ${inputs.length - 3} more` : ""}` : inputLabel(request) + " · existing sample labels preserved";
    const list = el("review-rules"); list.replaceChildren();
    for (const [rule, label] of Object.entries(qcFields)) {
      const adaptive = request.adaptive.includes(rule), value = request.thresholds[rule];
      if (!adaptive && value === null) continue;
      const item = document.createElement("li");
      item.textContent = `${label}: ` + (adaptive ? `MAD · ${request.mad_scope === "pooled" ? "all input cells pooled" : "within each sample"}` : `${value}${rule === "max_pct_mt" ? "%" : ""}`);
      list.append(item);
    }
    if (!list.children.length) { const item = document.createElement("li"); item.textContent = "All Off · no shared cell or gene filters"; list.append(item); }
    if (request.adaptive.length) {
      const item = document.createElement("li"); item.className = "hint";
      item.textContent = `MAD multiplier ${request.mad_multiplier}; counts/genes ${request.mad_transform === "log1p" ? "log1p for threshold estimation only" : "untransformed"}; mitochondrial % untransformed.`;
      list.append(item);
    }
    el("review-doublets").textContent = request.doublets.mode === "off" ? "Off · not assessed" : `${request.doublets.mode === "score" ? "Score only" : "Remove predicted doublets"} · group by ${request.doublets.batch_key} · expected rate ${request.doublets.expected_rate} · ${request.doublets.threshold === null ? "automatic score threshold" : `threshold ${request.doublets.threshold}`} · pauses after scoring`;
    el("review-mitochondrial").textContent = request.mt_prefix ? `Gene symbol prefix ${request.mt_prefix} · case insensitive` : "No prefix · mitochondrial matching disabled";
    const pauses = [request.pause_after_metrics && "after metrics", request.pause_after_preview && "before export"].filter(Boolean);
    el("review-pauses").textContent = pauses.length ? "Pause " + pauses.join(" and ") : "Automatic review pauses off; warnings and doublet scoring can still pause the run";
    el("review-next").textContent = request.pause_after_metrics ? "Next: import raw counts and calculate QC metrics, then pause. Continue from run progress to build QC rules. The report opens once those rules are built." : "Next: run with these settings. The report opens after QC rules are built; review warnings and filter effects before using exported counts.";
  }

  function go(index) {
    if (index > step && !validate(index - 1)) return;
    message();
    if (index === 2) summarize();
    show(index);
  }

  function updateRun(run) {
    const hidden = el("setup-card").hidden;
    el("edit-setup").hidden = !hidden || ["running", "pause_requested", "cancelling"].includes(run.status);
    if (!hidden) return;
    el("setup-heading").textContent = {completed: "QC complete", paused: "QC paused", failed: "QC needs attention", cancelling: "Stopping QC", cancelled: "QC stopped"}[run.status] || "Running QC";
    el("setup-description").textContent = run.name || inputLabel(run.request);
  }

  function started(run) {
    const wasEditing = !el("setup-card").hidden;
    el("setup-card").hidden = true;
    updateRun(run);
    if (wasEditing) el("progress-title").focus();
  }

  function reset() {
    el("setup-card").hidden = false;
    el("shared-qc-filters").open = false;
    show(0, false);
    updateHints();
  }

  function updateHints() {
    const active = Object.keys(qcFields).filter(rule => el(rule + "-mode").value !== "off").length;
    el("shared-filter-summary").textContent = active ? `${active} active` : "All Off";
    el("doublet-summary").textContent = {off: "Off", score: "Score only", remove: "Remove predicted"}[el("doublet-mode").value];
    el("mt-match-summary").textContent = el("mt-prefix").value ? el("mt-prefix").value + " prefix" : "Disabled";
  }

  function initialize() {
    for (let index = 0; index < 3; index++) el("setup-step-" + index).addEventListener("click", () => go(index));
    el("setup-back").addEventListener("click", () => go(step - 1));
    el("setup-next").addEventListener("click", () => go(step + 1));
    el("edit-setup").addEventListener("click", () => {
      el("setup-card").hidden = false; el("edit-setup").hidden = true;
      el("setup-heading").textContent = "Analysis settings";
      el("setup-description").textContent = "Edit the inputs or rules to create a new revision.";
      go(0);
    });
    el("setup").addEventListener("change", updateHints);
    el("mt-prefix").addEventListener("input", updateHints);
    reset();
  }

  return {initialize, validate, updateRun, started, reset, ready: () => step === 2, next: () => go(step + 1)};
})();
