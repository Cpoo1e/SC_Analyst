"use strict";

const QCWorkspace = (() => {
  const el = (id) => document.getElementById(id);
  const labels = {n_genes: "Detected genes", total_counts: "Total counts", pct_mt: "Mitochondrial %", pct_ribo: "Ribosomal %", pct_hb: "Haemoglobin %"};
  const ruleLabels = {min_genes: "Minimum genes", max_genes: "Maximum genes", min_counts: "Minimum counts", max_counts: "Maximum counts", max_pct_mt: "Maximum mitochondrial %", doublet: "Predicted doublet"};
  const axisRules = {n_genes: ["min_genes", "max_genes"], total_counts: ["min_counts", "max_counts"], pct_mt: ["max_pct_mt"]};
  let run = null, data = null, overrides = {}, gene = null, viewport = null, polygon = [], cellId = null;
  let focusedRule = null, onlyRule = false, metricAvailability = {};
  let version = 0, loading = false, initialized = false, timer = null, gesture = null, hovered = null, checkpoint = null;
  let controller = null, geometry = null, dirty = false, valid = false, sampleInitialized = false;
  let previewQueued = false, draftDistributions = null;
  const ruleMetric = Object.fromEntries(Object.entries(axisRules).flatMap(([metric, rules]) => rules.map(rule => [rule, metric])));

  function settings() { return {sample_overrides: structuredClone(overrides)}; }

  function selectionRequest() {
    return {settings: {...run.request, model: null, ...thresholdSettings(), ...settings()}, sample: el("ws-sample").value,
      include_distributions: dirty && (el("distributions").open || el("distribution-statistics").open),
      x: el("ws-x").value, y: el("ws-y").value, log_x: el("ws-log-x").checked, log_y: el("ws-log-y").checked,
      color: el("ws-color").value, gene_id: gene?.id || null, polygon, cell_id: cellId, viewport, display: el("ws-display").value, rule: focusedRule, rule_only: onlyRule};
  }

  function invalidateSelection() {
    polygon = []; cellId = null;
    focusedRule = null; onlyRule = false;
    el("rule-only").checked = false;
  }

  function schedule(resetView = false, live = false) {
    if (!live) renderExceptions();
    if (!run?.completed.includes("metrics")) return;
    if (resetView) viewport = null;
    el("ws-apply").disabled = el("drawer-apply").disabled = el("ws-export").disabled = true;
    el("draft-actions").hidden = !dirty;
    valid = false;
    if (live && loading) { previewQueued = true; return; }
    previewQueued = false;
    version++;
    controller?.abort();
    loading = true;
    clearTimeout(timer);
    timer = setTimeout(load, live ? 75 : 150);
  }

  async function load() {
    const ownVersion = ++version;
    previewQueued = false;
    controller?.abort();
    controller = new AbortController();
    loading = true;
    valid = false;
    el("draft-retention").setAttribute("aria-busy", "true");
    el("drawer-status").textContent = "Updating preview…";
    el("ws-apply").disabled = el("drawer-apply").disabled = el("ws-export").disabled = true;
    try {
      const response = await fetch(`/api/runs/${run.id}/qc/workspace`, {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(selectionRequest()), signal: controller.signal});
      const result = await response.json();
      if (ownVersion !== version) return;
      if (previewQueued && !response.ok) return;
      if (!response.ok) throw new Error(typeof result.detail === "string" ? result.detail : JSON.stringify(result.detail));
      data = result; viewport = result.view;
      render();
      if (previewQueued) return;
      el("ws-status").textContent = result.doublets_pending ? "Preview excludes pending doublet analysis." : "";
      el("drawer-status").textContent = dirty ? "Preview updated." : "";
      loading = false;
      valid = true;
      el("ws-export").disabled = false;
      el("ws-apply").disabled = ["running", "pause_requested", "cancelling"].includes(run.status);
      el("drawer-apply").disabled = el("ws-apply").disabled || !dirty;
    } catch (error) {
      if (ownVersion === version && error.name !== "AbortError") {
        loading = false;
        el("ws-status").textContent = error.message;
        el("drawer-status").textContent = error.message;
        el("ws-apply").disabled = el("drawer-apply").disabled = el("ws-export").disabled = true;
        el("ws-scope").textContent = "Invalid draft · showing the last valid result";
      }
    } finally {
      if (ownVersion === version && previewQueued) { loading = false; schedule(false, true); }
      else if (ownVersion === version) el("draft-retention").removeAttribute("aria-busy");
    }
  }

  function render() {
    const summary = data.summary;
    el("draft-retention").innerHTML = `<span class="retention-label">${dirty ? "Draft filters" : "Current filters"}</span><strong>${number(summary.scope_retained)} <small>/ ${number(summary.scope_cells)} retained</small></strong><span>${number(summary.scope_cells - summary.scope_retained)} excluded</span>`;
    el("selection-summary").textContent = data.selection_active ? `Inspect cells · ${number(summary.selected_cells)} selected` : "Inspect cells";
    el("draft-actions").hidden = !dirty;
    el("ws-basis").textContent = data.basis + (!el("ws-sample").value ? " Combined view shows shared values and common adaptive limits. Sample exceptions still apply." : "");
    el("ws-scatter-title").textContent = `${labels[el("ws-y").value]} vs ${labels[el("ws-x").value]}`;
    el("ws-gene-name").hidden = el("ws-color").value !== "gene";
    const focused = summary.rules.find((item) => item.rule === focusedRule);
    el("rule-impact").textContent = focused ? `${ruleLabels[focusedRule]}: ${number(focused.scope_cells)} cells fail · ${number(focused.unique_cells)} fail this rule alone · ${number(summary.selected_cells)} highlighted.` : "Click a rule to highlight affected cells. Selecting cells does not remove them.";
    el("rule-only").disabled = !focusedRule;
    el("rule-only-label").hidden = !focusedRule;
    el("cell-rule-select").replaceChildren(new Option("All cells", ""));
    for (const item of summary.rules) el("cell-rule-select").add(new Option(`${ruleLabels[item.rule]} · ${number(item.scope_cells)}`, item.rule));
    el("cell-rule-select").value = focusedRule || "";
    el("ws-selection-title").textContent = data.selection_active ? "Selected cells" : "All cells in scope";
    const stats = [[number(summary.selected_cells), "Cells"], [number(summary.selected_percent) + "%", "Of sample scope"], [number(summary.selected_retained), "Draft retained"], [number(summary.selected_excluded), "Draft excluded"], [number(summary.medians.total_counts), "Median counts"], [number(summary.medians.n_genes), "Median genes"], [number(summary.medians.pct_mt) + "%", "Median mitochondrial"]];
    if (summary.doublets) stats.push([number(summary.doublets.median_score), "Median doublet score"], [number(summary.doublets.predicted_cells), "Predicted doublets"], [number(summary.doublets.unassessed_cells), "Without a doublet call"]);
    el("ws-summary").innerHTML = '<div class="stats selection-stats">' + stats.map(([value, label]) => `<div class="stat"><strong>${escapeHtml(value)}</strong><span>${escapeHtml(label)}</span></div>`).join("") + `</div><p class="hint">Draft retention across scope: ${number(summary.scope_retained)} / ${number(summary.scope_cells)} cells. Rules can overlap.</p>`;
    renderExclusions();
    const warnings = [...data.warnings, ...(data.doublets.warnings || [])];
    for (const name of new Set([el("ws-x").value, el("ws-y").value])) if (metricAvailability[name] === false || name === "pct_mt" && !data.mt_available) warnings.push(`${labels[name]} is unavailable: no matching genes were identified. Stored zeros do not establish biological absence.`);
    el("ws-warnings").innerHTML = warnings.map((text) => `<p class="warning">${escapeHtml(text)}</p>`).join("");
    el("ws-display-note").textContent = data.density ? `Aggregated density: all ${number(data.visible_cells)} cells in this viewport contribute. Tile category colour shows the dominant category; hover for its share. Continuous colour is the mean of available values. Region selections use exact cell coordinates.` : data.sampled ? `Sampled display: ${number(data.drawn_points)} of ${number(data.visible_cells)} visible cells. Region selections and summaries still use every matching cell. Click selects only the clicked cell.` : `Individual cells: ${number(data.drawn_points)} visible points. Click a point or draw a region; zoom does not change the selection.`;
    el("ws-display-summary").textContent = data.density ? `Density · all ${number(data.visible_cells)} visible cells` : data.sampled ? `Sampled · ${number(data.drawn_points)} of ${number(data.visible_cells)} visible cells` : `${number(data.drawn_points)} individual cells`;
    el("ws-legend").innerHTML = data.legend.map((item) => `<span><svg width="12" height="12" aria-hidden="true"><rect width="12" height="12" fill="${escapeHtml(item.color)}"/></svg>${escapeHtml(item.label)}</span>`).join("");
    if (data.legend_note) el("ws-legend").innerHTML += `<span>${escapeHtml(data.legend_note)}</span>`;
    if (!data.legend.length) el("ws-legend").textContent = `${el("ws-color").value === "gene" ? "Raw counts per cell" : "Doublet score"}: ${number(data.color_range[0])} (pale) → ${number(data.color_range[1])} (blue). Grey: unassessed.`;
    el("ws-draft-note").textContent = `${dirty ? "Unsaved threshold changes. " : ""}Sample overrides: ${Object.keys(overrides).join(", ") || "none"}. Apply creates a revision and pauses before export.`;
    syncBounds();
    syncEditor();
    if (data.distributions || draftDistributions) renderDistributions(data.distributions, data.distributions ? data.thresholds : null);
    draftDistributions = data.distributions;
    renderExceptions();
    draw();
  }

  function renderExclusions() {
    const summary = data.summary;
    const count = (value, total) => `${number(value)} (${total ? number(100 * value / total) + "%" : "—"})`;
    const columns = ["Rule", "Cells failing (% of scope)", "Failing this rule alone (% of scope)"];
    if (data.selection_active) columns.push("Selected cells failing (% of selection)");
    const rows = summary.rules.map((item) => [ruleLabels[item.rule] || item.rule, count(item.scope_cells, summary.scope_cells), count(item.unique_cells, summary.scope_cells), ...(data.selection_active ? [count(item.cells, summary.selected_cells)] : [])]);
    el("ws-failures").innerHTML = table(columns, rows);
    el("ws-exclusion-basis").textContent = `${dirty ? "Draft" : "Current"} filters · ${el("ws-sample").value || "all samples"} · ${number(summary.scope_cells)} cells. Percentages use the full scope.${data.selection_active ? " The selected column uses selected cells." : ""} Rules can overlap.`;
  }

  function focusRule(rule, alone = false) {
    focusedRule = rule; onlyRule = Boolean(rule && alone); polygon = []; cellId = null;
    if (rule) for (const id of ["selection-inspector", "cell-workspace", "removals"]) el(id).open = true;
    el("rule-only").checked = onlyRule;
    schedule();
  }

  function renderExceptions() {
    const list = el("qc-added-exceptions");
    list.replaceChildren();
    let count = 0;
    for (const [sample, rules] of Object.entries(overrides)) for (const [rule, value] of Object.entries(rules)) {
      count++;
      const row = document.createElement("li"), text = document.createElement("span"), title = document.createElement("strong"), detail = document.createElement("small");
      title.textContent = sample;
      detail.textContent = `${ruleLabels[rule] || rule}: ` + (value === null ? "Off for this sample" : value === "adaptive" ? "MAD within this sample" : `${rule.startsWith("min_") ? "≥" : "≤"} ${number(value)}${rule === "max_pct_mt" ? "%" : ""}`);
      text.append(title, detail);
      const actions = document.createElement("span"); actions.className = "exception-actions";
      const edit = document.createElement("button"); edit.type = "button"; edit.className = "text-button"; edit.textContent = "Edit";
      edit.disabled = !data || !ruleLabels[rule] || ![...el("ws-sample").options].some(option => option.value === sample);
      edit.setAttribute("aria-label", `Edit ${ruleLabels[rule] || rule} exception for ${sample}`);
      edit.addEventListener("click", () => {
        if (el("ws-sample").value !== sample) { el("ws-sample").value = sample; el("ws-sample").dispatchEvent(new Event("change")); }
        syncBounds();
        const field = el("ws-mode-" + rule);
        field.closest("details").open = true; field.focus(); field.scrollIntoView({block: "center"});
      });
      const remove = document.createElement("button"); remove.type = "button"; remove.className = "icon-button"; remove.textContent = "×";
      remove.setAttribute("aria-label", `Remove ${ruleLabels[rule] || rule} exception for ${sample}`);
      remove.title = "Restore the shared rule";
      remove.addEventListener("click", () => {
        delete overrides[sample][rule];
        if (!Object.keys(overrides[sample]).length) delete overrides[sample];
        dirty = true; schedule();
      });
      actions.append(edit, remove); row.append(text, actions); list.append(row);
    }
    el("qc-exception-count").textContent = String(count);
    if (!count) { const empty = document.createElement("li"); empty.className = "hint"; empty.textContent = "No sample exceptions. Shared QC rules apply."; list.append(empty); }
  }

  function syncBounds() {
    const sample = el("ws-sample").value;
    const host = el("ws-bounds");
    const pooled = el("mad-scope").value === "pooled";
    el("qc-reference-note").textContent = (pooled ? "Shared MAD uses all input cells with equal weight per cell; larger samples contribute more." : "Shared adaptive rules calculate a separate median and MAD within each sample.") + (sample ? " Explicit exceptions below take precedence." : " Combined view applies every sample's resolved rules. Choose a sample to inspect or change its exceptions; varying thresholds are shown in the Samples table.");
    if (host.dataset.sample !== sample) {
      host.dataset.sample = sample;
      host.replaceChildren();
      if (sample) for (const [rule, label] of Object.entries(ruleLabels)) {
        if (rule === "doublet") continue;
        const field = document.createElement("label");
        field.textContent = label;
        const mode = document.createElement("select");
        mode.id = "ws-mode-" + rule;
        mode.setAttribute("aria-label", label + " exception mode");
        mode.setAttribute("form", "qc-settings");
        for (const [value, text] of [["inherit", "Inherit shared rule"], ["off", "Off for this sample"], ["value", "Value for this sample"], ["adaptive", "Adaptive MAD within this sample"]]) mode.add(new Option(text, value));
        const input = document.createElement("input");
        input.id = "ws-bound-" + rule; input.type = "number"; input.min = "0";
        input.setAttribute("aria-label", label + " exception value");
        input.setAttribute("form", "qc-settings");
        input.step = rule.endsWith("genes") ? "1" : "any";
        if (rule === "max_pct_mt") input.max = "100";
        input.placeholder = "No bound";
        input.addEventListener("input", () => {
          if (!input.checkValidity() || !input.value) return;
          setBound(rule, Number(input.value));
        });
        input.addEventListener("change", () => {
          if (input.value && input.reportValidity()) setBound(rule, Number(input.value));
        });
        mode.addEventListener("change", () => {
          input.disabled = mode.value !== "value";
          input.required = mode.value === "value";
          if (mode.value === "inherit") {
            if (overrides[sample]) { delete overrides[sample][rule]; if (!Object.keys(overrides[sample]).length) delete overrides[sample]; }
            dirty = true; schedule();
          } else if (mode.value === "value") {
            if (input.value.trim()) setBound(rule, Number(input.value));
            else { valid = false; el("drawer-apply").disabled = true; input.focus(); input.reportValidity(); }
          } else setBound(rule, mode.value === "adaptive" ? "adaptive" : null);
        });
        const resolved = document.createElement("small"); resolved.id = "ws-resolved-" + rule; resolved.className = "hint";
        field.append(mode, input, resolved); host.append(field);
      }
      if (!sample) host.textContent = "Use Shared rules below to change defaults for every sample. Select an individual sample above to add an exception.";
    }
    if (sample && data.thresholds[sample]) for (const rule of Object.keys(ruleLabels)) {
      const input = el("ws-bound-" + rule);
      const mode = el("ws-mode-" + rule);
      if (!mode) continue;
      const overridden = Object.hasOwn(overrides[sample] || {}, rule), value = overrides[sample]?.[rule];
      mode.value = !overridden ? "inherit" : value === "adaptive" ? "adaptive" : value === null ? "off" : "value";
      if (input && document.activeElement !== input) input.value = data.thresholds[sample][rule] ?? "";
      input.disabled = mode.value !== "value" || rule === "max_pct_mt" && !data.mt_available;
      input.required = mode.value === "value" && !input.disabled;
      el("ws-resolved-" + rule).textContent = `Resolved: ${data.thresholds[sample][rule] === null ? "Off" : number(data.thresholds[sample][rule])} · ${overridden ? mode.value === "adaptive" ? "within-sample MAD exception" : "sample exception" : "inherited " + (el(rule + "-mode").value === "adaptive" ? pooled ? "pooled MAD" : "within-sample MAD" : "shared rule")}`;
    }
  }

  function setBound(rule, value) {
    const sample = el("ws-sample").value;
    if (sample) {
      overrides[sample] ||= {};
      overrides[sample][rule] = value;
    } else {
      const mode = el(rule + "-mode");
      mode.value = value === null ? "off" : "value";
      el(rule).value = value ?? "";
      mode.dispatchEvent(new Event("change"));
    }
    dirty = true;
    schedule(false, true);
  }

  function syncEditor() {
    const sample = el("ws-sample").value, picker = el("ws-rule");
    const axes = ["x", "y"];
    const visible = axes.flatMap(axis => axisRules[el("ws-" + axis).value] || []);
    const bounds = sample ? data.thresholds[sample] : QCPlots.commonThresholds(data.thresholds);
    for (const option of picker.options) option.disabled = option.value === "max_pct_mt" && !data.mt_available;
    if (!visible.includes(picker.value) || picker.selectedOptions[0]?.disabled) {
      const rules = visible.filter(rule => rule !== "max_pct_mt" || data.mt_available);
      picker.value = rules.find(rule => bounds[rule] != null) || rules[0] || "";
    }
    const rule = picker.value, input = el("ws-value"), slider = el("ws-slider");
    const scope = el("ws-scope");
    scope.textContent = sample ? `Edits apply to ${sample} only` : "Shared rule · sample exceptions take precedence";
    input.disabled = slider.disabled = el("ws-off").disabled = !rule;
    if (!rule) { input.value = ""; scope.textContent = "Choose a threshold to show its metric on the plot."; return; }
    scope.textContent += " · Drag a line or use the slider to set a fixed value.";
    if (previewQueued || gesture?.mode === "threshold") return;
    const axis = axes.find(axis => el("ws-" + axis).value === ruleMetric[rule]);
    const mt = rule === "max_pct_mt";
    const shared = el(rule + "-mode").value;
    const value = !sample && shared === "value" ? Number(el(rule).value) : !sample && shared === "off" ? null : bounds[rule];
    input.step = rule.endsWith("genes") ? "1" : "any";
    input.max = mt ? "100" : "";
    if (document.activeElement !== input) input.value = value ?? "";
    input.placeholder = !sample && shared === "adaptive" && value == null ? "Varies" : "Off";
    slider.step = mt ? "0.1" : "1";
    const extent = Math.ceil(rawValue(data.bounds[axis === "x" ? 1 : 3], axis));
    slider.max = mt ? Math.min(100, Math.max(1, extent, value)) : Math.max(1, extent, value);
    slider.value = value ?? (rule.startsWith("max") ? slider.max : 0);
  }

  function editThreshold(value) {
    const rule = el("ws-rule").value;
    el("ws-value").value = value ?? "";
    if (value !== null) el("ws-slider").value = value;
    setBound(rule, value);
    draw();
  }

  function applyDraft() {
    if (loading) return;
    const form = el("qc-settings"), drawer = el("filter-dialog");
    if (!form.checkValidity()) { if (!drawer.open) drawer.showModal(); form.reportValidity(); return; }
    document.querySelector(".workspace-dialog[open]")?.close();
    if (drawer.open) drawer.close();
    form.requestSubmit();
  }

  function plotValue(value, axis) {
    return el("ws-log-" + axis).checked ? Math.log10(value + 1) : value;
  }

  function rawValue(value, axis) {
    return el("ws-log-" + axis).checked ? 10 ** value - 1 : value;
  }

  function pointColor(value) {
    if (value === null || !Number.isFinite(value)) return "#a9b0ba";
    const fraction = Math.max(0, Math.min(1, (value - data.color_range[0]) / (data.color_range[1] - data.color_range[0] || 1)));
    return `rgb(${Math.round(223 - 193 * fraction)},${Math.round(237 - 145 * fraction)},${Math.round(250 - 76 * fraction)})`;
  }

  function draw() {
    if (!data) return;
    const canvas = el("ws-canvas"), ratio = window.devicePixelRatio || 1;
    const theme = SCTheme.colors();
    const width = canvas.clientWidth, height = canvas.clientHeight;
    if (width < 110 || height < 100) return;
    canvas.width = Math.round(width * ratio); canvas.height = Math.round(height * ratio);
    const ctx = canvas.getContext("2d");
    ctx.scale(ratio, ratio); ctx.fillStyle = theme.background; ctx.fillRect(0, 0, width, height);
    const left = 72, top = 24, right = width - 24, bottom = height - 56;
    const view = viewport || data.view;
    const sx = (x) => left + (x - view[0]) / (view[1] - view[0]) * (right - left);
    const sy = (y) => bottom - (y - view[2]) / (view[3] - view[2]) * (bottom - top);
    geometry = {left, top, right, bottom, sx, sy, width, height,
      dx: (x) => view[0] + (x - left) / (right - left) * (view[1] - view[0]),
      dy: (y) => view[2] + (bottom - y) / (bottom - top) * (view[3] - view[2]), lines: []};
    ctx.font = "12px system-ui"; ctx.textAlign = "right";
    for (let tick = 0; tick <= 5; tick++) {
      const x = view[0] + tick / 5 * (view[1] - view[0]), y = view[2] + tick / 5 * (view[3] - view[2]);
      ctx.strokeStyle = theme.grid; ctx.beginPath(); ctx.moveTo(sx(x), top); ctx.lineTo(sx(x), bottom); ctx.moveTo(left, sy(y)); ctx.lineTo(right, sy(y)); ctx.stroke();
      ctx.fillStyle = theme.muted; ctx.textAlign = "center"; ctx.fillText(number(x), sx(x), bottom + 20);
      ctx.textAlign = "right"; ctx.fillText(number(y), left - 9, sy(y) + 4);
    }
    ctx.save(); ctx.beginPath(); ctx.rect(left, top, right - left, bottom - top); ctx.clip();
    const peak = Math.max(1, ...data.tiles.map((item) => item.cells));
    for (const tile of data.tiles) {
      ctx.globalAlpha = 0.35 + 0.65 * Math.min(1, Math.log1p(tile.cells) / Math.log1p(peak));
      ctx.fillStyle = tile.color || pointColor(tile.value);
      ctx.fillRect(sx(tile.x0), sy(tile.y1), sx(tile.x1) - sx(tile.x0) + 0.5, sy(tile.y0) - sy(tile.y1) + 0.5);
      if (data.selection_active && tile.selected) { ctx.globalAlpha = 1; ctx.strokeStyle = theme.selection; ctx.strokeRect(sx(tile.x0), sy(tile.y1), sx(tile.x1) - sx(tile.x0), sy(tile.y0) - sy(tile.y1)); }
    }
    ctx.globalAlpha = 1;
    for (const point of data.points) {
      ctx.fillStyle = point.color || pointColor(point.value);
      ctx.globalAlpha = data.selection_active && !point.selected ? 0.2 : 0.8;
      ctx.beginPath(); ctx.arc(sx(point.x), sy(point.y), data.points.length > 4000 ? 2 : 3, 0, Math.PI * 2); ctx.fill();
      if (data.selection_active && point.selected) { ctx.strokeStyle = theme.selection; ctx.stroke(); }
    }
    ctx.globalAlpha = 1;
    const sample = el("ws-sample").value;
    const thresholds = sample ? data.thresholds[sample] : QCPlots.commonThresholds(data.thresholds);
    for (const axis of ["x", "y"]) {
      for (const rule of axisRules[el("ws-" + axis).value] || []) {
        const mode = el(rule + "-mode").value;
        const explicit = sample ? overrides[sample]?.[rule] : mode === "value" ? Number(el(rule).value) : mode === "off" ? null : undefined;
        const bound = explicit === null || typeof explicit === "number" ? explicit : thresholds[rule];
        if (bound === null || bound === undefined) continue;
        const value = plotValue(bound, axis);
        const pixel = axis === "x" ? sx(value) : sy(value);
        if (pixel < (axis === "x" ? left : top) || pixel > (axis === "x" ? right : bottom)) continue;
        geometry.lines.push({axis, rule, pixel});
        ctx.strokeStyle = theme.threshold; ctx.lineWidth = 1.5; ctx.setLineDash([6, 4]); ctx.beginPath();
        if (axis === "x") { ctx.moveTo(pixel, top); ctx.lineTo(pixel, bottom); }
        else { ctx.moveTo(left, pixel); ctx.lineTo(right, pixel); }
        ctx.stroke(); ctx.setLineDash([]); ctx.fillStyle = theme.threshold; ctx.font = "11px system-ui";
        ctx.beginPath(); ctx.arc(axis === "x" ? pixel : right - 14, axis === "x" ? bottom - 14 : pixel, 5, 0, 2 * Math.PI); ctx.fill();
        const upper = rule.startsWith("max_");
        ctx.textAlign = axis === "x" && upper ? "right" : "left";
        const labelY = axis === "x" ? top + (upper ? 30 : 15) : Math.max(top + 14, pixel - 6);
        const offset = axis === "y" && upper ? labelY < top + 28 ? 14 : -14 : 0;
        ctx.fillText(`${el("ws-sample").value ? "" : "Shared: "}${ruleLabels[rule]} ${number(bound)}`, axis === "x" ? pixel + (upper ? -4 : 4) : left + 6, labelY + offset);
      }
    }
    const shape = gesture?.mode === "rectangle" ? rectangle(gesture.start, gesture.last).map(([x, y]) => [geometry.dx(x), geometry.dy(y)]) : gesture?.mode === "lasso" ? gesture.path.map(([x, y]) => [geometry.dx(x), geometry.dy(y)]) : polygon;
    if (shape.length) {
      ctx.beginPath(); shape.forEach(([x, y], index) => index ? ctx.lineTo(sx(x), sy(y)) : ctx.moveTo(sx(x), sy(y))); ctx.closePath();
      ctx.fillStyle = theme.selectionFill; ctx.fill(); ctx.strokeStyle = theme.selection; ctx.setLineDash([4, 3]); ctx.stroke(); ctx.setLineDash([]);
    }
    ctx.restore(); ctx.lineWidth = 1; ctx.strokeStyle = theme.border; ctx.strokeRect(left, top, right - left, bottom - top);
    ctx.fillStyle = theme.text; ctx.textAlign = "center";
    ctx.fillText((el("ws-log-x").checked ? "log10(" : "") + labels[el("ws-x").value] + (el("ws-log-x").checked ? " + 1)" : ""), (left + right) / 2, height - 12);
    ctx.save(); ctx.translate(16, (top + bottom) / 2); ctx.rotate(-Math.PI / 2);
    ctx.fillText((el("ws-log-y").checked ? "log10(" : "") + labels[el("ws-y").value] + (el("ws-log-y").checked ? " + 1)" : ""), 0, 0); ctx.restore();
  }

  function rectangle(start, end) { return [[start[0], start[1]], [end[0], start[1]], [end[0], end[1]], [start[0], end[1]]]; }

  function position(event) {
    const box = el("ws-canvas").getBoundingClientRect();
    return [Math.max(geometry.left, Math.min(geometry.right, event.clientX - box.left)), Math.max(geometry.top, Math.min(geometry.bottom, event.clientY - box.top))];
  }

  function zoom(factor, anchor = null) {
    if (!data) return;
    const view = viewport || data.view;
    const center = anchor || [(view[0] + view[1]) / 2, (view[2] + view[3]) / 2];
    viewport = view.map((value, index) => center[index < 2 ? 0 : 1] + (value - center[index < 2 ? 0 : 1]) * factor);
    clampView(); draw(); schedule();
  }

  function clampView() {
    if (!data || !viewport) return;
    for (const offset of [0, 2]) {
      const low = data.bounds[offset], high = data.bounds[offset + 1], domain = high - low;
      const span = Math.max(domain / 10000, Math.min(domain, viewport[offset + 1] - viewport[offset]));
      const start = Math.max(low, Math.min(high - span, viewport[offset]));
      viewport[offset] = start; viewport[offset + 1] = start + span;
    }
  }

  function inspect(event) {
    if (!data || !geometry || gesture) return;
    const [x, y] = position(event);
    hovered = null;
    const tip = el("ws-tooltip");
    if (data.density) {
      const dx = geometry.dx(x), dy = geometry.dy(y);
      const tile = data.tiles.find((item) => dx >= item.x0 && dx <= item.x1 && dy >= item.y0 && dy <= item.y1);
      if (tile) tip.textContent = `${number(tile.cells)} cells · ${number(tile.retained)} draft retained · ${number(tile.selected)} selected${tile.category ? ` · dominant ${tile.category}: ${number(tile.dominant_cells)} / ${number(tile.cells)}` : ` · mean ${number(tile.value)}`}`;
      else tip.textContent = "";
    } else {
      let nearest = 64;
      for (const point of data.points) {
        const distance = (geometry.sx(point.x) - x) ** 2 + (geometry.sy(point.y) - y) ** 2;
        if (distance < nearest) { hovered = point; nearest = distance; }
      }
      tip.textContent = hovered ? `${hovered.id} · ${number(hovered.genes)} genes · ${number(hovered.counts)} counts · ${number(hovered.mt)}% mitochondrial · ${hovered.retained ? "draft retained" : "draft excluded"}${hovered.category ? " · " + hovered.category : " · value " + number(hovered.value)}` : "";
    }
    tip.hidden = !tip.textContent;
  }

  function initialize() {
    initialized = true;
    const picker = el("ws-rule"), input = el("ws-value"), slider = el("ws-slider");
    picker.add(new Option("Choose threshold", ""));
    picker.options[0].disabled = true;
    for (const rule of Object.keys(ruleMetric)) picker.add(new Option(ruleLabels[rule], rule));
    picker.addEventListener("change", () => {
      const metric = ruleMetric[picker.value];
      if (![el("ws-x").value, el("ws-y").value].includes(metric)) {
        const axis = el(metric === "total_counts" ? "ws-x" : "ws-y");
        axis.value = metric;
        axis.dispatchEvent(new Event("change"));
      } else syncEditor();
    });
    slider.addEventListener("input", () => editThreshold(slider.valueAsNumber));
    input.addEventListener("input", () => {
      if (input.value && input.checkValidity()) {
        slider.value = input.value;
        setBound(picker.value, input.valueAsNumber);
        draw();
      }
    });
    input.addEventListener("blur", () => { if (data && !loading) syncEditor(); });
    el("ws-off").addEventListener("click", () => editThreshold(null));
    for (const id of ["distributions", "distribution-statistics"]) el(id).addEventListener("toggle", () => {
      if (dirty && el(id).open && !draftDistributions) schedule();
    });
    const plotSettings = el("plot-settings");
    document.addEventListener("click", (event) => {
      for (const menu of [plotSettings, ...document.querySelectorAll(".chart-menu[open]")]) {
        if (menu.open && (!menu.contains(event.target) || menu !== plotSettings && event.target.closest("button"))) menu.open = false;
      }
    });
    el("linked-qc").addEventListener("keydown", (event) => {
      const menu = event.target.closest("#plot-settings,.chart-menu");
      if (event.key === "Escape" && menu?.open) { event.preventDefault(); menu.open = false; menu.querySelector("summary").focus(); }
    });
    for (const id of ["ws-sample", "ws-x", "ws-y", "ws-log-x", "ws-log-y"]) el(id).addEventListener("change", () => {
      invalidateSelection();
      input.disabled = slider.disabled = el("ws-off").disabled = true;
      el("ws-bounds").dataset.sample = "pending";
      schedule(true);
    });
    el("ws-sample").addEventListener("change", () => {
      if (el("sample-select").value !== el("ws-sample").value) {
        el("sample-select").value = el("ws-sample").value;
        el("sample-select").dispatchEvent(new Event("change"));
      }
    });
    for (const id of ["ws-color", "ws-display"]) el(id).addEventListener("change", () => schedule());
    el("qc-settings").addEventListener("input", event => {
      if (event.target.type === "number" && event.target.checkValidity()) { dirty = true; schedule(false, true); }
    });
    el("qc-settings").addEventListener("change", (event) => { dirty = true; if (["doublet-mode", "doublet-batch", "doublet-rate"].includes(event.target.id) && el("ws-color").value === "doublet_score") el("ws-color").value = "retention"; schedule(); });
    el("cell-rule-select").addEventListener("change", () => focusRule(el("cell-rule-select").value || null));
    el("rule-only").addEventListener("change", () => focusRule(focusedRule, el("rule-only").checked));
    el("ws-clear-selection").addEventListener("click", () => { invalidateSelection(); schedule(); });
    el("ws-reset-draft").addEventListener("click", () => { overrides = Object.assign(Object.create(null), structuredClone(run.request.sample_overrides || {})); fillThresholdSettings(run.request); dirty = false; schedule(); });
    el("ws-inherit-bounds").addEventListener("click", () => { const sample = el("ws-sample").value; if (sample) { delete overrides[sample]; dirty = true; schedule(); } });
    el("ws-apply").addEventListener("click", applyDraft);
    el("drawer-apply").addEventListener("click", applyDraft);
    el("ws-zoom-in").addEventListener("click", () => zoom(0.7));
    el("ws-zoom-out").addEventListener("click", () => zoom(1 / 0.7));
    el("ws-reset-view").addEventListener("click", () => schedule(true));
    const expand = el("ws-fullscreen");
    expand.addEventListener("click", () => {
      const open = expand.closest("dialog");
      if (open) { open.close(); return; }
      const dialog = document.createElement("dialog");
      dialog.className = "workspace-dialog";
      dialog.setAttribute("aria-label", "Explore cells");
      const nodes = [el("draft-retention").parentElement, el("ws-status"), el("linked-qc")];
      const positions = nodes.map(node => {
        const mark = document.createComment("workspace");
        node.replaceWith(mark);
        dialog.append(node);
        return mark;
      });
      dialog.addEventListener("close", () => {
        positions.forEach((mark, index) => mark.replaceWith(nodes[index]));
        dialog.remove();
        expand.textContent = "Expand";
        expand.focus({preventScroll: true});
        requestAnimationFrame(draw);
      }, {once: true});
      expand.textContent = "Collapse";
      document.body.append(dialog);
      dialog.showModal();
      expand.focus();
      draw();
    });
    document.addEventListener("keydown", event => {
      if (event.key === "Escape" && !event.defaultPrevented && !el("filter-dialog").open) expand.closest("dialog")?.close();
    });
    el("ws-export").addEventListener("click", () => {
      if (!data || !valid || loading) return;
      const source = el("ws-canvas"), output = document.createElement("canvas"), ratio = window.devicePixelRatio || 1;
      const width = source.width / ratio, height = source.height / ratio;
      const legends = data.legend.length ? data.legend.map((item) => ({...item, text: item.label})) : [{text: `${el("ws-color").value === "gene" ? "Raw expression" : "Doublet score"}: ${number(data.color_range[0])} (pale) to ${number(data.color_range[1])} (blue); grey = unassessed.`}];
      output.width = source.width; output.height = source.height + (102 + legends.length * 19) * ratio;
      const theme = SCTheme.colors();
      const context = output.getContext("2d"); context.scale(ratio, ratio); context.fillStyle = theme.background; context.fillRect(0, 0, width, output.height / ratio);
      context.fillStyle = theme.text; context.font = "12px system-ui";
      context.fillText(`QC draft · ${el("ws-sample").value || "All samples"} · ${el("ws-color").selectedOptions[0].textContent}${el("ws-color").value === "gene" ? " [" + gene.id + "]" : ""}`, 12, 20, width - 24);
      context.drawImage(source, 0, 32, width, height);
      context.fillText(`Run ${run.id} · selected ${number(data.summary.selected_cells)} / ${number(data.summary.scope_cells)} · draft excluded ${number(data.summary.scope_cells - data.summary.scope_retained)}`, 12, height + 50, width - 24);
      context.fillText(`${data.density ? "Aggregated density" : data.sampled ? "Sampled points" : "Individual cells"} · ${number(data.visible_cells)} visible cells · selection summaries use all matching cells.`, 12, height + 69, width - 24);
      legends.forEach((item, index) => { if (item.color) { context.fillStyle = item.color; context.fillRect(12, height + 80 + index * 19, 10, 10); } context.fillStyle = theme.text; context.fillText(item.text, item.color ? 28 : 12, height + 90 + index * 19, width - 40); });
      if (data.legend_note) context.fillText(data.legend_note, 12, height + 90 + legends.length * 19, width - 24);
      const link = document.createElement("a"); link.download = `qc-cells-${run.id.slice(0, 8)}.png`; link.href = output.toDataURL("image/png"); link.click();
    });
    const canvas = el("ws-canvas");
    canvas.addEventListener("wheel", (event) => {
      if (!geometry || (document.activeElement !== canvas && !event.ctrlKey && !event.metaKey)) return;
      event.preventDefault(); const [x, y] = position(event); zoom(Math.exp(Math.max(-0.5, Math.min(0.5, event.deltaY * 0.002))), [geometry.dx(x), geometry.dy(y)]);
    }, {passive: false});
    canvas.addEventListener("keydown", (event) => {
      if (["+", "=", "-", "0", "Home", "ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown"].includes(event.key) && data) {
        event.preventDefault();
        if (["+", "="].includes(event.key)) zoom(0.7);
        else if (event.key === "-") zoom(1 / 0.7);
        else if (["0", "Home"].includes(event.key)) schedule(true);
        else {
          const axis = ["ArrowLeft", "ArrowRight"].includes(event.key) ? 0 : 2;
          const delta = (viewport[axis + 1] - viewport[axis]) * (["ArrowLeft", "ArrowDown"].includes(event.key) ? -0.15 : 0.15);
          viewport[axis] += delta; viewport[axis + 1] += delta; clampView(); draw(); schedule();
        }
      }
    });
    function nearestLine(point) {
      let best = null, distance = 13;
      for (const line of geometry.lines) {
        const delta = Math.abs(line.pixel - point[line.axis === "x" ? 0 : 1]);
        if (delta < distance || (delta === distance && line.rule === picker.value)) { best = line; distance = delta; }
      }
      return best;
    }
    canvas.addEventListener("pointerdown", (event) => {
      if (!data || loading || event.button !== 0) return;
      if (geometry?.width !== canvas.clientWidth || geometry?.height !== canvas.clientHeight) draw();
      if (!geometry) return;
      canvas.focus({preventScroll:true}); inspect(event);
      const start = position(event);
      let mode = el("ws-tool").value;
      const line = nearestLine(start);
      if (line && mode === "pan") mode = "threshold";
      if (mode === "threshold") {
        if (!line) { el("ws-scope").textContent = "Use the slider to add a threshold, then drag its amber line."; return; }
        picker.value = line.rule;
        syncEditor();
      }
      gesture = {mode, start, last: start, path: [start], view: [...viewport], line, point: hovered};
      canvas.setPointerCapture(event.pointerId); el("ws-tooltip").hidden = true;
    });
    canvas.addEventListener("pointermove", (event) => {
      if (!gesture) {
        if (!geometry) return;
        const line = ["threshold", "pan"].includes(el("ws-tool").value) && nearestLine(position(event));
        canvas.style.cursor = line ? line.axis === "x" ? "ew-resize" : "ns-resize" : "";
        inspect(event); return;
      }
      const point = position(event); gesture.last = point;
      if (gesture.mode === "pan") {
        const dx = (point[0] - gesture.start[0]) / (geometry.right - geometry.left) * (gesture.view[1] - gesture.view[0]);
        const dy = (point[1] - gesture.start[1]) / (geometry.bottom - geometry.top) * (gesture.view[3] - gesture.view[2]);
        viewport = [gesture.view[0] - dx, gesture.view[1] - dx, gesture.view[2] + dy, gesture.view[3] + dy]; clampView();
      } else if (gesture.mode === "lasso" && gesture.path.length < 950 && Math.hypot(point[0] - gesture.path.at(-1)[0], point[1] - gesture.path.at(-1)[1]) > 4) gesture.path.push(point);
      else if (gesture.mode === "threshold") {
        const {axis, rule} = gesture.line;
        let value = Math.max(0, rawValue(axis === "x" ? geometry.dx(point[0]) : geometry.dy(point[1]), axis));
        value = rule === "max_pct_mt" ? Math.min(100, Math.round(value * 100) / 100) : Math.round(value);
        if (value !== input.valueAsNumber) editThreshold(value);
        return;
      }
      draw();
    });
    canvas.addEventListener("pointerup", (event) => {
      if (!gesture) return;
      const current = gesture; gesture = null;
      if (canvas.hasPointerCapture(event.pointerId)) canvas.releasePointerCapture(event.pointerId);
      const distance = Math.hypot(current.last[0] - current.start[0], current.last[1] - current.start[1]);
      if (current.mode === "pan" && distance < 4 && current.point) { polygon = []; cellId = current.point.id; }
      else if (current.mode === "rectangle" && distance > 4) { polygon = rectangle(current.start, current.last).map(([x, y]) => [geometry.dx(x), geometry.dy(y)]); cellId = null; }
      else if (current.mode === "lasso" && current.path.length >= 3) { polygon = current.path.map(([x, y]) => [geometry.dx(x), geometry.dy(y)]); cellId = null; }
      if (current.mode !== "threshold") schedule();
      else if (!loading) syncEditor();
    });
    canvas.addEventListener("pointercancel", () => { gesture = null; draw(); schedule(); });
    canvas.addEventListener("pointerleave", () => { el("ws-tooltip").hidden = true; });
    new ResizeObserver(() => requestAnimationFrame(draw)).observe(canvas);
  }

  function update(nextRun, report) {
    const first = !run;
    const changed = checkpoint !== nextRun.completed.join("|");
    run = nextRun;
    if (!initialized) initialize();
    if (first) overrides = Object.assign(Object.create(null), structuredClone(run.request.sample_overrides || {}));
    el("ws-apply").disabled = loading || !valid || !data || ["running", "pause_requested", "cancelling"].includes(run.status);
    el("drawer-apply").disabled = el("ws-apply").disabled || !dirty;
    if (!report) { if (first) renderExceptions(); return; }
    metricAvailability = report.metric_availability || {};
    checkpoint = run.completed.join("|");
    const previous = el("ws-sample").value;
    el("ws-sample").replaceChildren(new Option("All samples (combined)", ""));
    for (const sample of Object.keys(report.samples)) el("ws-sample").add(new Option(sample, sample));
    if (Object.hasOwn(report.samples, previous)) el("ws-sample").value = previous;
    else if (!sampleInitialized && Object.keys(report.samples).length === 1) el("ws-sample").value = Object.keys(report.samples)[0];
    sampleInitialized = true;
    const color = el("ws-color").value;
    for (const option of [...el("ws-color").options]) if (option.value.startsWith("annotation__") || option.value.startsWith("metadata__")) option.remove();
    const annotationNames = data?.annotations || [...new Set((report.annotations || []).map((item) => "annotation__" + item.column))];
    for (const name of annotationNames) el("ws-color").add(new Option(name.split("__", 2)[1], name));
    el("ws-color").value = color;
    for (const option of el("ws-color").options) {
      if (option.value === "doublet_score") option.disabled = !run.completed.includes("doublets") || run.request.doublets?.mode === "off";
      if (option.value === "gene") option.disabled = !gene;
    }
    if (changed) schedule();
  }

  function selectGene(nextGene) {
    gene = nextGene;
    el("ws-gene-name").textContent = `Expression colour: ${gene.symbol || gene.id} [${gene.id}] · original raw counts`;
    for (const option of el("ws-color").options) if (option.value === "gene") option.disabled = false;
    if (el("ws-color").value === "gene") schedule();
  }

  document.addEventListener("qc-view-change", () => { el("plot-settings").open = false; requestAnimationFrame(() => { draw(); }); });
  document.addEventListener("sc-theme-change", () => requestAnimationFrame(draw));
  return {update, settings, selectGene, focusRule, get dirty() { return dirty; }};
})();
