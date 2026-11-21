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
  assert.equal(fields["ws-compare-genes"].disabled, false);
  assert.equal(context.valid, true);
});

test("failed workspace drafts keep applying and gene comparison disabled", async () => {
  const {context, pending, fields} = workspaceLoader();
  const load = context.load();
  pending[0].resolve({ok: false, json: async () => ({detail: "Minimum threshold cannot exceed maximum threshold."})});
  await load;
  assert.match(fields["ws-status"].textContent, /Minimum threshold/);
  assert.equal(fields["ws-apply"].disabled, true);
  assert.equal(fields["ws-compare-genes"].disabled, true);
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
