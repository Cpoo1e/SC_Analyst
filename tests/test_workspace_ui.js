const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

function workspaceLoader() {
  const filename = path.join(__dirname, "..", "sc_analyst", "static", "workspace.js");
  const source = fs.readFileSync(filename, "utf8");
  const pending = [], rendered = [], fields = {};
  const context = vm.createContext({version: 0, controller: null, loading: false, valid: false, viewport: null, data: null, dirty: false,
    run: {id: "a".repeat(32), status: "paused"}, AbortController,
    el: (id) => fields[id] ||= {disabled: false, textContent: ""},
    selectionRequest: () => ({}), render: () => rendered.push(context.data),
    fetch: () => new Promise((resolve, reject) => pending.push({resolve, reject}))});
  const start = source.indexOf("  async function load()");
  const end = source.indexOf("\n  function render()", start);
  assert.ok(start >= 0 && end > start);
  new vm.Script(source.slice(start, end), {filename}).runInContext(context);
  return {context, pending, rendered, fields};
}

test("older workspace responses cannot overwrite the latest draft or selection", async () => {
  const {context, pending, rendered, fields} = workspaceLoader();
  const first = context.load(), second = context.load();
  const latest = {view: [0, 2, 0, 3], basis: "latest draft", selection_active: true, summary: {selected_cells: 2}};
  pending[1].resolve({ok: true, json: async () => latest});
  await second;
  pending[0].resolve({ok: true, json: async () => ({basis: "stale draft"})});
  await first;
  assert.deepEqual(rendered, [latest]);
  assert.equal(fields["ws-status"].textContent, "");
  assert.equal(fields["ws-export"].disabled, false);
  assert.equal(context.valid, true);
});

test("failed workspace drafts keep applying and plot export disabled", async () => {
  const {context, pending, fields} = workspaceLoader();
  const load = context.load();
  pending[0].resolve({ok: false, json: async () => ({detail: "Minimum threshold cannot exceed maximum threshold."})});
  await load;
  assert.match(fields["ws-status"].textContent, /Minimum threshold/);
  assert.equal(fields["ws-apply"].disabled, true);
  assert.equal(fields["ws-export"].disabled, true);
  assert.equal(context.valid, false);
});

test("a stale workspace error does not replace the latest result", async () => {
  const {context, pending, fields} = workspaceLoader();
  const first = context.load(), second = context.load();
  pending[1].resolve({ok: true, json: async () => ({view: [0, 1, 0, 1], basis: "current", selection_active: false, summary: {selected_cells: 4}})});
  await second;
  pending[0].reject(new Error("old request failed"));
  await first;
  assert.equal(fields["ws-status"].textContent, "");
  assert.equal(context.data.basis, "current");
  assert.equal(fields["ws-apply"].disabled, false);
});

test("a compact workspace keeps pending doublet coverage visible", async () => {
  const {context, pending, fields} = workspaceLoader();
  const load = context.load();
  pending[0].resolve({ok: true, json: async () => ({view: [0, 1, 0, 1], doublets_pending: true, selection_active: false, summary: {selected_cells: 4}})});
  await load;
  assert.equal(fields["ws-status"].textContent, "Preview excludes pending doublet analysis.");
  assert.equal(context.valid, true);
});

function linkedDistribution({metric = "total_counts", log = false, available = true, bounds = {}} = {}) {
  const source = fs.readFileSync(path.join(__dirname, "..", "sc_analyst", "static", "workspace.js"), "utf8");
  const fields = {}, plots = [];
  const context = vm.createContext({
    data: {bounds: [0, 3, 0, 4], distribution: {metric, log, before: {histogram: {edges: [0, 1, 2], counts: [2, 3]}},
      after: {histogram: {counts: [1, 1]}}, selected: {histogram: {counts: [0, 1]}}},
      mt_available: available, selection_active: true, thresholds: {a: {min_counts: 1, max_counts: 9, min_genes: 2, max_genes: 8, max_pct_mt: 10, ...bounds}}},
    metricAvailability: {[metric]: available},
    number: String,
    labels: {total_counts: "Total counts", n_genes: "Detected genes", pct_mt: "Mitochondrial %", pct_ribo: "Ribosomal %", pct_hb: "Haemoglobin %"},
    ruleLabels: {min_counts: "Min counts", max_counts: "Max counts", min_genes: "Min genes", max_genes: "Max genes", max_pct_mt: "Max mt"},
    axisRules: {total_counts: ["min_counts", "max_counts"], n_genes: ["min_genes", "max_genes"], pct_mt: ["max_pct_mt"]},
    el: (id) => fields[id] ||= {id, value: "a"}, empty: (text) => text,
    QCPlots: {mount: (host, spec) => plots.push({id: host.id, spec})}
  });
  const start = source.indexOf("  function renderLinkedPlot()");
  const end = source.indexOf("\n  function focusRule", start);
  new vm.Script(source.slice(start, end)).runInContext(context);
  context.renderLinkedPlot();
  return {plots, fields};
}

test("one distribution links input, draft and highlighted cells to the shared metric", () => {
  const {plots} = linkedDistribution();
  assert.equal(plots.length, 1);
  assert.equal(plots[0].id, "ws-distribution");
  assert.deepEqual(Array.from(plots[0].spec.x), [0, 3]);
  const {spec} = plots[0];
  assert.deepEqual(Array.from(spec.series[0].counts), [2, 3]);
  assert.deepEqual(Array.from(spec.series[1].counts), [1, 1]);
  assert.deepEqual(Array.from(spec.series[2].counts), [0, 1]);
  assert.deepEqual(Array.from(spec.limits, (limit) => limit.value), [1, 9]);
});

test("changing the shared metric replaces the histogram and its matching bounds", () => {
  for (const [metric, title, limits] of [["n_genes", "Detected genes", 2], ["pct_mt", "Mitochondrial %", 1], ["pct_ribo", "Ribosomal %", 0], ["pct_hb", "Haemoglobin %", 0]]) {
    const {spec} = linkedDistribution({metric}).plots[0];
    assert.equal(spec.title, title + " distribution");
    assert.equal(spec.xLabel, title);
    assert.equal(spec.limits.length, limits);
  }
});

test("histogram thresholds use the shared log scale and preserve zero and disabled bounds", () => {
  const {spec} = linkedDistribution({log: true}).plots[0];
  assert.equal(spec.xLabel, "log10(Total counts + 1)");
  assert.deepEqual(Array.from(spec.edges), [0, 1, 2]);
  assert.deepEqual(Array.from(spec.limits, (limit) => limit.value), [Math.log10(2), 1]);
  assert.deepEqual(Array.from(spec.limits, (limit) => limit.displayValue), [1, 9]);
  assert.equal(spec.rangeFormat(0, 1), "0 – 9 (Total counts)");
  const disabled = linkedDistribution({log: true, bounds: {min_counts: 0, max_counts: null}}).plots[0].spec;
  assert.deepEqual(Array.from(disabled.limits, (limit) => limit.value), [0, null]);
});

test("unavailable percentage metrics explain missing measurements without drawing zeros", () => {
  for (const metric of ["pct_mt", "pct_ribo", "pct_hb"]) {
    const {plots, fields} = linkedDistribution({metric, available: false});
    assert.equal(plots.length, 0);
    assert.match(fields["ws-distribution"].innerHTML, /unavailable: no matching genes/);
  }
});
