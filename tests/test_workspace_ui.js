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

function linkedDistributions(mtAvailable = true) {
  const source = fs.readFileSync(path.join(__dirname, "..", "sc_analyst", "static", "workspace.js"), "utf8");
  const fields = {}, plots = [];
  const histogram = {edges: [0, 1, 2], counts: [2, 3]};
  const metrics = Object.fromEntries(["total_counts", "n_genes", "pct_mt"].map((name) => [name, {
    before: {histogram, n: 5}, after: {histogram: {counts: [1, 1]}, n: 2}, selected: {histogram: {counts: [0, 1]}}
  }]));
  const context = vm.createContext({
    data: {metrics, mt_available: mtAvailable, selection_active: true, thresholds: {a: {min_counts: 1, max_counts: 9, min_genes: 2, max_genes: 8, max_pct_mt: 10}}},
    labels: {total_counts: "Total counts", n_genes: "Detected genes", pct_mt: "Mitochondrial %"},
    ruleLabels: {min_counts: "Min counts", max_counts: "Max counts", min_genes: "Min genes", max_genes: "Max genes", max_pct_mt: "Max mt"},
    axisRules: {total_counts: ["min_counts", "max_counts"], n_genes: ["min_genes", "max_genes"], pct_mt: ["max_pct_mt"]},
    el: (id) => fields[id] ||= {id, value: "a"}, empty: (text) => text,
    QCPlots: {mount: (host, spec) => plots.push({id: host.id, spec})}
  });
  const start = source.indexOf("  function renderLinkedPlots()");
  const end = source.indexOf("\n  function focusRule", start);
  new vm.Script(source.slice(start, end)).runInContext(context);
  context.renderLinkedPlots();
  return {plots, fields};
}

test("three primary distributions link input, draft and selected cells to their own bounds", () => {
  const {plots} = linkedDistributions();
  assert.deepEqual(plots.map(({id}) => id), ["ws-dist-counts", "ws-dist-genes", "ws-dist-mt"]);
  for (const {spec} of plots) {
    assert.equal(spec.series.length, 3);
    assert.deepEqual(Array.from(spec.series[0].counts), [2, 3]);
    assert.deepEqual(Array.from(spec.series[1].counts), [1, 1]);
    assert.deepEqual(Array.from(spec.series[2].counts), [0, 1]);
  }
  assert.deepEqual(plots.map(({spec}) => Array.from(spec.limits, (limit) => limit.value)), [[1, 9], [2, 8], [10]]);
});

test("unavailable mitochondrial measurements show an explanation rather than a zero-valued plot", () => {
  const {plots, fields} = linkedDistributions(false);
  assert.equal(plots.length, 2);
  assert.match(fields["ws-dist-mt"].innerHTML, /unavailable: no matching genes/);
});
