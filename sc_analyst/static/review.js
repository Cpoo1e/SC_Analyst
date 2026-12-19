"use strict";

const QCReview = (() => {
  const views = ["overview", "cell-qc", "gene-qc", "samples", "methods"];
  const titles = {overview: ["Overview", "Saved quality-control results."], "cell-qc": ["Cell quality", "Explore the effect of your filters."], "gene-qc": ["Gene quality", "Inspect expression and gene filtering."], samples: ["Samples", "Compare retention and supplied metadata."], methods: ["Methods & export", "Review the recorded analysis and download results."]};
  const sections = {"cell-workspace": "cell-qc", distributions: "cell-qc", "distribution-statistics": "cell-qc", "selection-inspector": "cell-qc", "doublet-results": "cell-qc", removals: "cell-qc", "filter-settings": "cell-qc", "gene-inspector": "gene-qc", genes: "gene-qc", annotations: "samples", decisions: "methods", records: "methods", provenance: "methods", scope: "methods", adviser: "methods"};
  let currentRun = null, currentReport = null, comparisonVersion = 0, initialized = false, sampleSynced = false;

  function show(name, section = null, updateHash = true) {
    const view = views.includes(name) ? name : sections[name] || "overview";
    for (const key of views) {
      $("view-" + key).hidden = key !== view;
      $("tab-" + key).setAttribute("aria-selected", String(key === view));
      $("tab-" + key).tabIndex = key === view ? 0 : -1;
    }
    $("sample-context").hidden = ["samples", "methods"].includes(view);
    $("review-settings").hidden = view === "methods";
    $("view-title").textContent = titles[view][0];
    $("view-description").textContent = titles[view][1];
    const drawer = $("filter-dialog");
    if (drawer.open) drawer.close();
    const hash = "#" + (section || view);
    if (updateHash && location.hash !== hash) history.pushState(null, "", hash);
    if (section === "filter-settings") {
      drawer.showModal();
    } else if (section) {
      const target = $(section);
      if (target) {
        for (let ancestor = target; ancestor; ancestor = ancestor.parentElement) if (ancestor.tagName === "DETAILS") ancestor.open = true;
        requestAnimationFrame(() => target.scrollIntoView({block: "start"}));
      }
    }
    requestAnimationFrame(() => { window.dispatchEvent(new Event("resize")); document.dispatchEvent(new Event("qc-view-change")); });
  }

  function overviewModel(run, report, sample) {
    if (!report) return {input: null, retained: null, removed: null, rules: [], notAssessed: "Assessment pending"};
    const selected = report.samples[sample];
    const input = selected ? selected.before : report.totals.cells_before;
    const retained = report.filtered ? selected ? selected.retained : report.totals.cells_retained : null;
    const active = (report.thresholds || []).filter(rule => rule.parameter === "doublet"
      ? report.doublets?.mode === "remove" : rule.parameter !== "min_cells_per_gene" && rule.value !== null);
    let rules = active.filter(rule => rule.sample === sample && rule.parameter !== "doublet");
    if (!sample) {
      const combined = new Map();
      for (const rule of active) {
        const existing = combined.get(rule.parameter);
        if (!existing) combined.set(rule.parameter, {...rule, contributors: [rule.sample]});
        else {
          existing.contributors.push(rule.sample);
          for (const key of ["failed_cells", "unique_failures", "sample_cells"]) {
            existing[key] = existing[key] == null || rule[key] == null ? null : existing[key] + rule[key];
          }
        }
      }
      rules = [...combined.values()];
    }
    if (selected?.doublet_rule && report.doublets?.mode === "remove") rules.push(selected.doublet_rule);
    const notAssessed = ["Ambient RNA", "Empty-droplet calling", "Inferred cell types"];
    if (!report.doublets || report.doublets.mode === "off") notAssessed.unshift(run.request.doublets?.mode && run.request.doublets.mode !== "off" ? "Doublets (pending)" : "Doublets");
    else {
      const unresolved = selected ? selected.unassessed_cells :
        Object.values(report.doublets.groups).reduce((sum, group) => sum + group.unassessed_cells, 0);
      if (unresolved == null) notAssessed.unshift("Sample doublet coverage unavailable");
      else if (unresolved) notAssessed.unshift(`Doublet calls for ${number(unresolved)} cells`);
    }
    return {input, retained, removed: retained === null ? null : input - retained, rules, notAssessed: notAssessed.join(" · ")};
  }

  function renderOverview() {
    renderOverviewDistribution();
    const model = overviewModel(currentRun, currentReport, $("sample-select").value);
    $("overview-sample").textContent = $("sample-select").value || "All samples";
    const stats = [[model.input, "Input cells", "Before filtering"], [model.retained, "Retained cells", model.retained === null ? "Awaiting saved preview" : percent(model.retained, model.input) + " of input"], [model.removed, "Removed cells", model.removed === null ? "Awaiting saved preview" : percent(model.removed, model.input) + " of input"]];
    $("stats").innerHTML = stats.map(([value, label, caption]) => `<article class="stat"><span>${escapeHtml(label)}</span><strong>${number(value)}</strong><p>${escapeHtml(caption)}</p></article>`).join("");
    $("retention").innerHTML = model.retained === null ? empty("Preview your filters in Cells to see retention.") : `<div class="retention-value">${escapeHtml(percent(model.retained, model.input))}<span>of input cells retained</span></div><div class="retention-track"><svg viewBox="0 0 100 12" preserveAspectRatio="none" role="img" aria-label="${escapeHtml(percent(model.retained, model.input))} retained"><rect width="100" height="12" fill="#6c7b88"/><rect width="${model.input ? 100 * model.retained / model.input : 0}" height="12" fill="#559896"/></svg></div><div class="retention-labels"><span><i class="swatch retained"></i>Retained <strong>${number(model.retained)}</strong></span><span><i class="swatch removed"></i>Removed <strong>${number(model.removed)}</strong></span></div>`;
    const leadingRules = [...model.rules].sort((left, right) => (right.failed_cells ?? -1) - (left.failed_cells ?? -1)).slice(0, 3);
    const ruleScale = model.removed > 0 ? model.removed : model.input;
    $("overview-rules").innerHTML = leadingRules.length ? leadingRules.map(rule => {
      const title = rule.contributors ? "Applied to " + rule.contributors.join(", ") : "Inspect this rule";
      const detail = rule.failed_cells == null ? "Preview pending" : `${number(rule.unique_failures)} fail this rule alone`;
      const coverage = rule.contributors && rule.parameter !== "doublet" && rule.contributors.length < Object.keys(currentReport.samples).length
        ? ` · ${rule.contributors.length} of ${Object.keys(currentReport.samples).length} samples` : "";
      const width = ruleScale ? Math.min(100, 100 * (rule.failed_cells ?? 0) / ruleScale) : 0;
      return `<button class="rule-bar" type="button" title="${escapeHtml(title)}" data-overview-rule="${escapeHtml(rule.parameter)}"><span>${escapeHtml(rule.label)}</span><strong>${number(rule.failed_cells)}</strong><span class="rule-track"><svg viewBox="0 0 100 5" preserveAspectRatio="none" aria-hidden="true"><rect width="100" height="5" fill="var(--border)"/><rect width="${width}" height="5" fill="#6c7b88"/></svg></span><small>${detail}${coverage}</small></button>`;
    }).join("") + (model.rules.length > 3 ? `<button class="text-button" type="button" data-view="cell-qc">All ${model.rules.length} rules →</button>` : "") : empty(currentReport?.thresholds ? "No active cell filters." : "No saved filtering decisions yet.");
    $("rule-scale-note").textContent = `Bars scaled to ${number(ruleScale)} ${model.removed > 0 ? "removed" : "input"} cells. Rules overlap.`;
    $("not-assessed").textContent = model.notAssessed;
    const warnings = (currentRun.metrics?.warnings || []).length + (currentReport?.flags || []).length + (currentRun.decision?.warnings || []).length;
    $("overview-alerts").innerHTML = currentRun.preview?.empty_result ? '<p class="warning">The saved filters leave no cells or genes. Review settings before export.</p>' : warnings ? `<p class="hint">${number(warnings)} recorded warnings or limitations. <button class="text-button" type="button" data-view="methods">View methods and warnings →</button></p>` : "";
    if (currentReport) {
      const totals = currentReport.totals;
      $("gene-summary-stats").innerHTML = [[totals.genes_before, "Input genes"], [totals.genes_retained, "Retained genes"], [totals.genes_retained === null ? null : totals.genes_before - totals.genes_retained, "Removed genes"]].map(([value, label]) => `<article class="stat"><span>${label}</span><strong>${number(value)}</strong><p>Across all samples · saved results</p></article>`).join("");
      $("matrix-summary").innerHTML = table(["Saved measure", "Value"], Object.entries(totals).map(([key, value]) => [key.replaceAll("_", " "), number(value)])) + `<p class="hint">Input counts retained in the final matrix: ${percent(totals.final_counts, totals.input_counts)}.</p>`;
    }
  }

  function renderOverviewDistribution() {
    const host = $("overview-distribution"), name = $("overview-metric").value;
    const labels = {total_counts: "Total counts", n_genes: "Detected genes", pct_mt: "Mitochondrial %"};
    const sample = $("sample-select").value;
    const metric = (sample ? currentReport?.samples[sample] : currentReport?.combined)?.metrics[name];
    $("overview-distribution-basis").textContent = currentReport ? "Saved checkpoint · " + currentReport.after_basis + "." : "";
    if (!metric) { host.innerHTML = empty("Available after QC metrics."); return; }
    const available = currentReport.metric_availability?.[name] ?? (name !== "pct_mt" || currentReport.mt_available);
    if (!available) { host.innerHTML = empty(labels[name] + " is unavailable: no matching gene symbols were identified."); return; }
    mountHistogram(host, metric, labels[name], null, null, {menuControls: true, afterName: "Retained (saved)"});
  }

  async function loadComparisons() {
    if (!currentReport) return;
    const ownVersion = ++comparisonVersion;
    $("sample-comparison-status").textContent = "Reading saved sample and metadata summaries…";
    try {
      const data = await api(`/api/runs/${currentRun.id}/qc/samples?${new URLSearchParams({group_by: $("sample-group").value})}`);
      if (ownVersion !== comparisonVersion) return;
      const chosen = $("sample-group").value;
      $("sample-group").replaceChildren(new Option("Sample", ""));
      for (const name of data.columns) $("sample-group").add(new Option(name.split("__", 2)[1], name));
      $("sample-group").value = chosen;
      $("sample-comparison").innerHTML = table(["Sample", "Supplied label", "Input cells", "Retained", "% retained", "Removed", "Median counts (input)", "Median genes (input)", "Median mitochondrial % (input)"], data.rows.map((row) => [row.sample, row.label || "—", number(row.input), number(row.retained), percent(row.retained, row.input), number(row.removed), number(row.median_counts), number(row.median_genes), currentReport.mt_available ? number(row.median_mt) : "Unavailable"]));
      $("loaded-samples").innerHTML = '<div class="table-scroll"><table><thead><tr><th>Sample</th><th>Matrix source</th><th>Capture / library</th><th>Donor</th><th>Condition</th><th>Input cells</th><th>QC</th></tr></thead><tbody>' + (data.samples || []).map(row => `<tr><td>${escapeHtml(row.sample)}</td><td class="source-path">${escapeHtml(row.input_path)}</td><td>${escapeHtml(row.capture.join(", ") || "Not supplied")}</td><td>${escapeHtml(row.donor.join(", ") || "—")}</td><td>${escapeHtml(row.condition.join(", ") || "—")}</td><td>${number(row.input_cells)}</td><td><div class="sample-row-actions"><button type="button" class="text-button" data-sample-qc="${escapeHtml(row.sample)}">View QC</button><button type="button" class="text-button" data-sample-qc="${escapeHtml(row.sample)}" data-edit-rules>Exceptions</button></div></td></tr>`).join("") + '</tbody></table></div>';
      $("sample-comparison-status").textContent = `${data.basis}${data.total_groups > data.rows.length ? ` Showing ${number(data.rows.length)} of ${number(data.total_groups)} groups.` : ""}${!data.columns.length ? " No condition, donor or other grouping metadata was supplied." : ""}`;
    } catch (error) { if (ownVersion === comparisonVersion) $("sample-comparison-status").textContent = error.message; }
  }

  function updateRun(run) {
    currentRun = run;
    const name = run.name || (run.request.inputs?.length ? inputLabel(run.request) : run.request.input_path.replaceAll("\\", "/").split("/").filter(Boolean).at(-1) || "Local analysis");
    $("dataset-name").textContent = $("sidebar-dataset").textContent = $("sidebar-project-name").textContent = name;
    $("sidebar-run").textContent = `Run ${run.id.slice(0, 8)}${run.parent_id ? " · revision" : ""}`;
    $("resume").hidden = !["paused", "failed"].includes(run.status);
    $("pause").hidden = run.status !== "running";
    $("cancel").hidden = !["running", "pause_requested"].includes(run.status);
    const controls = document.querySelector(".run-checkpoint");
    const destination = $(run.status === "completed" ? "saved-run-controls" : "active-run-controls");
    if (controls.parentElement !== destination) destination.append(controls);
    const downloadable = run.artifacts.some((name) => name === "export/filtered_counts.h5ad");
    $("export-results").disabled = !downloadable && (!run.completed.includes("preview") || !["paused", "failed"].includes(run.status) || Boolean(run.preview?.empty_result));
  }

  function renderSavedThresholds() {
    const request = currentRun.request, resolved = currentRun.resolved_thresholds?.samples;
    $("sample-rule-basis").textContent = `Saved shared MAD reference: ${request.mad_scope === "pooled" ? "all input cells pooled, equal weight per cell" : "within each sample"}. Sample exceptions take precedence. Gene prevalence is calculated across all retained cells.`;
    if (!resolved) { $("sample-thresholds").innerHTML = empty("Resolved thresholds appear after the planning checkpoint. Preview draft rules in Cell QC."); return; }
    const labels = {min_genes: "Min genes", max_genes: "Max genes", min_counts: "Min counts", max_counts: "Max counts", max_pct_mt: "Max mitochondrial %"};
    $("sample-thresholds").innerHTML = '<div class="table-scroll"><table><thead><tr><th>Sample</th>' + Object.values(labels).map(label => `<th>${label}</th>`).join("") + '</tr></thead><tbody>' + Object.entries(resolved).map(([sample, bounds]) => `<tr><td><button class="text-button" type="button" data-sample-qc="${escapeHtml(sample)}" data-edit-rules>${escapeHtml(sample)}</button></td>${Object.keys(labels).map(rule => {
      const value = request.sample_overrides?.[sample]?.[rule], overridden = Object.hasOwn(request.sample_overrides?.[sample] || {}, rule);
      const source = overridden ? value === "adaptive" ? "Sample MAD" : value === null ? "Sample Off" : "Sample value" : request.adaptive?.includes(rule) ? request.mad_scope === "pooled" ? "Shared pooled MAD" : "Shared per-sample MAD" : bounds[rule] === null ? "Shared Off" : "Shared value";
      return `<td>${bounds[rule] === null ? "Off" : number(bounds[rule])}<small class="rule-origin">${escapeHtml(source)}</small></td>`;
    }).join("")}</tr>`).join("") + '</tbody></table></div>';
  }

  function render(run, report) {
    currentRun = run; currentReport = report;
    renderOverview();
    if (!report) return;
    renderSavedThresholds();
    if (!sampleSynced) {
      sampleSynced = true;
      if ($("ws-sample").value !== $("sample-select").value) {
        $("ws-sample").value = $("sample-select").value;
        $("ws-sample").dispatchEvent(new Event("change"));
      }
    }
    loadComparisons();
  }

  function initialize() {
    if (initialized) return;
    initialized = true;
    document.addEventListener("click", (event) => {
      const sampleButton = event.target.closest("[data-sample-qc]");
      if (sampleButton) {
        $("sample-select").value = sampleButton.dataset.sampleQc;
        $("sample-select").dispatchEvent(new Event("change"));
        show("cell-qc", sampleButton.hasAttribute("data-edit-rules") ? "filter-settings" : null);
        return;
      }
      const target = event.target.closest("[data-view]");
      if (target) { event.preventDefault(); show(target.dataset.view, target.dataset.section || null); }
      const rule = event.target.closest("[data-overview-rule]");
      if (rule) { show("cell-qc"); QCWorkspace.focusRule(rule.dataset.overviewRule); }
      if (event.target.closest("button.gene-link[data-gene-id]")) show("gene-qc");
    });
    for (const key of views) $("tab-" + key).addEventListener("keydown", (event) => {
      const index = views.indexOf(key);
      const next = ["ArrowRight", "ArrowDown"].includes(event.key) ? (index + 1) % views.length : ["ArrowLeft", "ArrowUp"].includes(event.key) ? (index + views.length - 1) % views.length : event.key === "Home" ? 0 : event.key === "End" ? views.length - 1 : null;
      if (next !== null) { event.preventDefault(); show(views[next]); $("tab-" + views[next]).focus(); }
    });
    $("review-settings").addEventListener("click", () => show("cell-qc", "filter-settings"));
    $("close-filters").addEventListener("click", () => $("filter-dialog").close());
    $("sample-select").addEventListener("change", () => {
      renderOverview();
      if ($("ws-sample").value !== $("sample-select").value) {
        $("ws-sample").value = $("sample-select").value;
        $("ws-sample").dispatchEvent(new Event("change"));
      }
    });
    $("sample-group").addEventListener("change", loadComparisons);
    $("overview-metric").addEventListener("change", renderOverviewDistribution);
    $("export-results").addEventListener("click", () => {
      const artifact = currentRun.artifacts.find((name) => name === "export/filtered_counts.h5ad");
      if (artifact) { const link = document.createElement("a"); link.href = `/api/runs/${currentRun.id}/artifacts/export/filtered_counts.h5ad`; link.download = "filtered_counts.h5ad"; link.click(); }
      else if (!$("export-results").disabled) $("resume").click();
    });
    document.addEventListener("toggle", (event) => { if (event.target.tagName === "DETAILS" && event.target.open) window.dispatchEvent(new Event("resize")); }, true);
    const fromHash = () => { const key = location.hash.slice(1); show(key, sections[key] ? key : null, false); };
    window.addEventListener("hashchange", fromHash);
    fromHash();
  }

  return {initialize, show, render, updateRun};
})();
