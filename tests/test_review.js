const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const source = fs.readFileSync(path.join(__dirname, "..", "sc_analyst", "static", "review.js"), "utf8");

function overview(run, report, sample = "a") {
  const start = source.indexOf("  function overviewModel(");
  const end = source.indexOf("\n  function renderOverview", start);
  const context = vm.createContext({number: String});
  new vm.Script(source.slice(start, end)).runInContext(context);
  return JSON.parse(JSON.stringify(context.overviewModel(run, report, sample)));
}

test("overview counts describe the selected sample and preserve pending state", () => {
  const run = {request: {doublets: {mode: "off"}}};
  const report = {filtered: true, samples: {a: {before: 10, retained: 7}}, totals: {cells_before: 100, cells_retained: 90}, thresholds: []};
  assert.deepEqual([overview(run, report).input, overview(run, report).retained, overview(run, report).removed], [10, 7, 3]);
  report.filtered = false;
  assert.equal(overview(run, report).retained, null);
  assert.equal(overview(run, report).removed, null);
});

test("assessed doublets are not labelled as wholly unassessed", () => {
  const run = {request: {doublets: {mode: "score"}}};
  const report = {filtered: false, samples: {a: {before: 10, unassessed_cells: 0}, b: {before: 8, unassessed_cells: 2}}, totals: {}, thresholds: [], doublets: {mode: "score", groups: {library: {unassessed_cells: 2}}}};
  assert.doesNotMatch(overview(run, report).notAssessed, /Doublet/);
  assert.match(overview(run, report, "b").notAssessed, /Doublet calls for 2 cells/);
  assert.match(overview(run, report, "").notAssessed, /Doublet calls for 2 cells/);
  delete report.doublets;
  assert.match(overview(run, report).notAssessed, /Doublets \(pending\)/);
});

test("overview rule impact never mixes counts from other samples", () => {
  const run = {request: {}};
  const report = {filtered: true, samples: {a: {before: 10, retained: 7}}, totals: {}, thresholds: [{sample: "a", parameter: "min_genes", failed_cells: 3}, {sample: "b", parameter: "min_genes", failed_cells: 20}, {sample: "All retained cells", parameter: "min_cells_per_gene", failed_genes: 100}]};
  assert.deepEqual(overview(run, report).rules.map((row) => row.failed_cells), [3]);
});

test("combined overview sums disjoint sample rule counts and preserves pending values", () => {
  const run = {request: {}};
  const report = {filtered: true, samples: {a: {before: 10, retained: 7}, b: {before: 20, retained: 15}}, totals: {cells_before: 30, cells_retained: 22}, thresholds: [
    {sample: "a", parameter: "min_genes", failed_cells: 3, unique_failures: 2, sample_cells: 10},
    {sample: "b", parameter: "min_genes", failed_cells: 5, unique_failures: 4, sample_cells: 20},
  ]};
  const result = overview(run, report, "");
  assert.deepEqual([result.input, result.retained, result.removed], [30, 22, 8]);
  assert.equal(result.rules[0].failed_cells, 8);
  assert.equal(result.rules[0].unique_failures, 6);
  report.thresholds[1].failed_cells = null;
  assert.equal(overview(run, report, "").rules[0].failed_cells, null);
});

test("combined impact skips disabled bounds while retaining measured zeros and pending active bounds", () => {
  const run = {request: {}};
  const report = {filtered: true, totals: {}, samples: {a: {}, b: {}, c: {}}, thresholds: [
    {sample: "a", parameter: "max_pct_mt", value: null, failed_cells: null, unique_failures: null},
    {sample: "b", parameter: "max_pct_mt", value: 10, failed_cells: 7, unique_failures: 4},
    {sample: "c", parameter: "max_pct_mt", value: 15, failed_cells: 0, unique_failures: 0},
    {sample: "b", parameter: "min_counts", value: null, failed_cells: null},
  ]};
  const {rules} = overview(run, report, "");
  assert.equal(rules.length, 1);
  assert.deepEqual(rules[0].contributors, ["b", "c"]);
  assert.deepEqual([rules[0].failed_cells, rules[0].unique_failures], [7, 4]);
  assert.equal(overview(run, report, "a").rules.length, 0);
  report.thresholds[2].failed_cells = null;
  assert.equal(overview(run, report, "").rules[0].failed_cells, null);
});

test("individual doublet exclusions remain sample scoped when a capture is shared", () => {
  const run = {request: {doublets: {mode: "remove"}}};
  const report = {filtered: true, totals: {}, samples: {a: {before: 10, retained: 9, doublet_rule: {parameter: "doublet", failed_cells: 1, unique_failures: 1}}}, doublets: {mode: "remove", batch_key: "capture", groups: {shared: {unassessed_cells: 0}}}, thresholds: [{sample: "Library shared", parameter: "doublet", failed_cells: 6}]};
  assert.equal(overview(run, report, "a").rules[0].failed_cells, 1);
  assert.equal(overview(run, report, "").rules[0].failed_cells, 6);
});

test("view navigation switches accessible panels and resolves old section links", () => {
  const fields = {};
  const element = () => ({hidden: false, open: false, tabIndex: -1, attributes: {}, parentElement: null, setAttribute(name, value) { this.attributes[name] = value; }, scrollIntoView() {}, showModal() { this.open = true; }, close() { this.open = false; }});
  const context = vm.createContext({$: (id) => fields[id] ||= element(), document: {addEventListener() {}, dispatchEvent() {}}, window: {dispatchEvent() {}}, Event: class {}, location: {hash: ""}, history: {pushState() {}}, requestAnimationFrame: (callback) => callback()});
  new vm.Script(source).runInContext(context);
  const review = vm.runInContext("QCReview", context);
  review.show("genes", "gene-inspector");
  assert.equal(fields["view-gene-qc"].hidden, false);
  assert.equal(fields["view-overview"].hidden, true);
  assert.equal(fields["tab-gene-qc"].attributes["aria-selected"], "true");
  assert.equal(fields["tab-gene-qc"].tabIndex, 0);
  review.show("methods");
  assert.equal(fields["sample-context"].hidden, true);
  assert.equal(fields["view-gene-qc"].hidden, true);
  review.show("cell-qc", "filter-settings");
  assert.equal(fields["filter-dialog"].open, true);
  assert.equal(fields["view-title"].textContent, "Cell quality");
  review.show("overview");
  assert.equal(fields["filter-dialog"].open, false);
  fields.distributions = {...element(), tagName: "DETAILS"};
  review.show("distributions", "distributions");
  assert.equal(fields.distributions.open, true);
  assert.equal(fields["view-cell-qc"].hidden, false);
  fields["distribution-statistics"] = {...element(), tagName: "DETAILS"};
  review.show("distribution-statistics", "distribution-statistics");
  assert.equal(fields["distribution-statistics"].open, true);
});

function overviewDistribution(report, metric = "total_counts", sample = "a") {
  const fields = {"overview-metric": {value: metric}, "sample-select": {value: sample}};
  const plots = [];
  const context = vm.createContext({
    currentReport: report, $: (id) => fields[id] ||= {}, empty: (text) => text,
    mountHistogram: (...args) => plots.push(args)
  });
  const start = source.indexOf("  function renderOverviewDistribution()");
  const end = source.indexOf("\n  async function loadComparisons", start);
  new vm.Script(source.slice(start, end)).runInContext(context);
  context.renderOverviewDistribution();
  return {fields, plots};
}

test("the Overview dropdown shows exactly one selected distribution from the saved sample", () => {
  const report = {samples: {a: {metrics: {total_counts: {before: {n: 10}}, n_genes: {before: {n: 11}}, pct_mt: {before: {n: 12}}}},
    b: {metrics: {total_counts: {before: {n: 20}}}}}, mt_available: true, after_basis: "Final matrix after cell and gene filtering"};
  const original = JSON.stringify(report);
  for (const name of ["total_counts", "n_genes", "pct_mt"]) {
    const {plots, fields} = overviewDistribution(report, name);
    assert.equal(plots.length, 1);
    assert.equal(plots[0][1], report.samples.a.metrics[name]);
    assert.equal(plots[0][5].menuControls, true);
    assert.equal(plots[0][5].afterName, "Retained (saved)");
    assert.match(fields["overview-distribution-basis"].textContent, /Saved checkpoint/);
  }
  assert.equal(overviewDistribution(report, "total_counts", "b").plots[0][1].before.n, 20);
  assert.equal(JSON.stringify(report), original);
});

test("unavailable Overview mitochondrial measurements produce an explanation", () => {
  const report = {samples: {a: {metrics: {pct_mt: {before: {n: 10}}}}}, mt_available: false, after_basis: "Input metrics"};
  const {plots, fields} = overviewDistribution(report, "pct_mt");
  assert.equal(plots.length, 0);
  assert.match(fields["overview-distribution"].innerHTML, /unavailable/);
});

test("combined Overview distributions use the saved full population", () => {
  const report = {samples: {a: {metrics: {total_counts: {before: {n: 5}}}}}, combined: {metrics: {total_counts: {before: {n: 11}}}}, mt_available: true, after_basis: "Saved preview"};
  const {plots} = overviewDistribution(report, "total_counts", "");
  assert.equal(plots.length, 1);
  assert.equal(plots[0][1].before.n, 11);
});

test("Overview waits for saved metrics instead of showing empty synthetic distributions", () => {
  const {plots, fields} = overviewDistribution(null);
  assert.equal(plots.length, 0);
  assert.equal(fields["overview-distribution-basis"].textContent, "");
  assert.match(fields["overview-distribution"].innerHTML, /Available after QC metrics/);
});
