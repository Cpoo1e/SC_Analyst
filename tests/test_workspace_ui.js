const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

function workspaceLoader() {
  const filename = path.join(__dirname, "..", "sc_analyst", "static", "workspace.js");
  const source = fs.readFileSync(filename, "utf8");
  const pending = [], rendered = [], fields = {};
  const context = vm.createContext({version: 0, controller: null, loading: false, valid: false, viewport: null, data: null, dirty: false, previewQueued: false,
    run: {id: "a".repeat(32), status: "paused"}, AbortController,
    el: (id) => fields[id] ||= {disabled: false, textContent: "", setAttribute() {}, removeAttribute() {}},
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

function exclusionSummary(selectionActive, dirty = false, selectedCells = 5) {
  const source = fs.readFileSync(path.join(__dirname, "..", "sc_analyst", "static", "workspace.js"), "utf8");
  const fields = {}, tables = [];
  const context = vm.createContext({
    data: {selection_active: selectionActive, summary: {scope_cells: 100, selected_cells: selectedCells, rules: [
      {rule: "min_genes", scope_cells: 40, unique_cells: 30, cells: selectedCells ? 2 : 0},
      {rule: "max_pct_mt", scope_cells: 20, unique_cells: 10, cells: selectedCells ? 1 : 0}
    ]}}, dirty, ruleLabels: {min_genes: "Minimum genes", max_pct_mt: "Maximum mitochondrial %"}, number: String,
    el: (id) => fields[id] ||= {value: "sample_a"},
    table: (columns, rows) => { tables.push(JSON.parse(JSON.stringify({columns, rows}))); return "Rendered table"; }
  });
  const start = source.indexOf("  function renderExclusions()");
  const end = source.indexOf("\n  function focusRule", start);
  new vm.Script(source.slice(start, end)).runInContext(context);
  context.renderExclusions();
  return {fields, tables};
}

test("one exclusion table shows full-scope failures and unique failures without duplicate selected counts", () => {
  const {fields, tables} = exclusionSummary(false);
  assert.equal(tables.length, 1);
  assert.deepEqual(tables[0].columns, ["Rule", "Cells failing (% of scope)", "Failing this rule alone (% of scope)"]);
  assert.deepEqual(tables[0].rows, [["Minimum genes", "40 (40%)", "30 (30%)"], ["Maximum mitochondrial %", "20 (20%)", "10 (10%)"]]);
  assert.match(fields["ws-exclusion-basis"].textContent, /Current filters · sample_a · 100 cells/);
});

test("draft exclusions keep selected failures distinct from totals across the full scope", () => {
  const {fields, tables} = exclusionSummary(true, true);
  assert.equal(tables[0].columns.at(-1), "Selected cells failing (% of selection)");
  assert.deepEqual(tables[0].rows[0], ["Minimum genes", "40 (40%)", "30 (30%)", "2 (40%)"]);
  assert.deepEqual(tables[0].rows[1], ["Maximum mitochondrial %", "20 (20%)", "10 (10%)", "1 (20%)"]);
  assert.match(fields["ws-exclusion-basis"].textContent, /Draft filters/);
});

test("an empty selection has no defined failure percentage", () => {
  const {tables} = exclusionSummary(true, false, 0);
  assert.equal(tables[0].rows[0].at(-1), "0 (—)");
  assert.doesNotMatch(JSON.stringify(tables), /NaN|Infinity/);
});

function workspaceExceptions() {
  const source = fs.readFileSync(path.join(__dirname, "../sc_analyst/static/workspace.js"), "utf8");
  const fields = {}, scheduled = [];
  function element() {
    return {children: [], events: {}, attributes: {}, value: "", append(...items) { this.children.push(...items); },
      replaceChildren(...items) { this.children = items; }, addEventListener(type, handler) { this.events[type] = handler; },
      dispatchEvent(event) { this.events[event.type]?.(event); }, setAttribute(name, value) { this.attributes[name] = value; },
      closest() { return fields.details ||= {}; }, focus() { this.focused = true; }, scrollIntoView() {}};
  }
  const get = id => fields[id] ||= element();
  get("ws-sample").options = [{value: ""}, {value: "A"}, {value: "B"}];
  const saved = {A: {max_pct_mt: 12, max_counts: "adaptive"}, B: {min_genes: null}};
  const context = vm.createContext({overrides: structuredClone(saved), data: {}, dirty: false, number: String,
    ruleLabels: {max_pct_mt: "Maximum mitochondrial %", max_counts: "Maximum counts", min_genes: "Minimum genes"},
    el: get, document: {createElement: element}, Event: class { constructor(type) { this.type = type; } }, syncBounds() {},
    schedule() { scheduled.push(JSON.parse(JSON.stringify(context.overrides))); context.renderExceptions(); }});
  const start = source.indexOf("  function renderExceptions()");
  const end = source.indexOf("\n  function syncBounds", start);
  new vm.Script(source.slice(start, end)).runInContext(context);
  context.renderExceptions();
  return {fields, get, context, saved, scheduled};
}

test("the report lists every saved exception and Edit selects its sample and rule", () => {
  const {get, context} = workspaceExceptions();
  const rows = get("qc-added-exceptions").children;
  assert.equal(rows.length, 3);
  assert.equal(get("qc-exception-count").textContent, "3");
  assert.match(rows[0].children[0].children[1].textContent, /≤ 12%/);
  assert.match(rows[1].children[0].children[1].textContent, /MAD within this sample/);
  assert.match(rows[2].children[0].children[1].textContent, /Off for this sample/);
  rows[2].children[1].children[0].events.click();
  assert.equal(get("ws-sample").value, "B");
  assert.equal(get("ws-mode-min_genes").focused, true);
  assert.equal(get("details").open, true);
  assert.equal(context.dirty, false);
});

test("removing report exceptions updates only the draft and clears empty sample groups", () => {
  const {get, context, saved, scheduled} = workspaceExceptions();
  get("qc-added-exceptions").children[0].children[1].children[1].events.click();
  assert.deepEqual(scheduled.at(-1), {A: {max_counts: "adaptive"}, B: {min_genes: null}});
  assert.equal(context.dirty, true);
  get("qc-added-exceptions").children[0].children[1].children[1].events.click();
  assert.deepEqual(scheduled.at(-1), {B: {min_genes: null}});
  get("qc-added-exceptions").children[0].children[1].children[1].events.click();
  assert.deepEqual(scheduled.at(-1), {});
  assert.equal(get("qc-exception-count").textContent, "0");
  assert.match(get("qc-added-exceptions").children[0].textContent, /Shared QC rules apply/);
  assert.equal(saved.A.max_pct_mt, 12);
});
