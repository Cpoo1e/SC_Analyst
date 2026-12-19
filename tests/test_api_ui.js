const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

test("shared API client preserves GET and explicit JSON POST requests", async () => {
  const requests = [];
  const context = vm.createContext({fetch: async (url, options) => { requests.push({url, options}); return {ok: true, json: async () => ({id: "result"})}; }});
  new vm.Script(fs.readFileSync(path.join(__dirname, "..", "sc_analyst", "static", "api.js"), "utf8")).runInContext(context);
  assert.equal((await context.api("/api/runs")).id, "result");
  await context.api("/api/runs/id/pause", {});
  assert.equal(requests[0].options.method, undefined);
  assert.equal(requests[1].options.method, "POST");
  assert.equal(requests[1].options.headers["Content-Type"], "application/json");
  assert.equal(requests[1].options.body, "{}");
});

test("shared API client keeps actionable server errors", async () => {
  const context = vm.createContext({fetch: async () => ({ok: false, json: async () => ({detail: "Choose a matrix."})})});
  new vm.Script(fs.readFileSync(path.join(__dirname, "..", "sc_analyst", "static", "api.js"), "utf8")).runInContext(context);
  await assert.rejects(context.api("/api/runs", {}), /Choose a matrix/);
});

test("shared API client gives an actionable error for gateway HTML instead of JSON", async () => {
  const context = vm.createContext({fetch: async () => ({ok: false, status: 502, json: async () => { throw new SyntaxError("HTML"); }})});
  new vm.Script(fs.readFileSync(path.join(__dirname, "../sc_analyst/static/api.js"), "utf8")).runInContext(context);
  await assert.rejects(context.api("/api/runs"), /unreadable response.*HTTP 502/);
});

test("setup rejects obsolete responses and failures for the same run or a cleared selection", async () => {
  const pending = [], rendered = [];
  const context = vm.createContext({runRequest: 0, selected: null, api: () => new Promise((resolve, reject) => pending.push({resolve, reject})), renderRun: run => rendered.push(run.status), refreshHistory: async () => {}});
  const source = fs.readFileSync(path.join(__dirname, "../sc_analyst/static/app.js"), "utf8");
  new vm.Script(source.slice(source.indexOf("async function loadRun("), source.indexOf("\nasync function browse("))).runInContext(context);
  const first = context.loadRun("a"), next = context.loadRun("a");
  pending[1].resolve({status: "paused"}); await next;
  pending[0].resolve({status: "running"}); await first;
  assert.deepEqual(rendered, ["paused"]);
  const obsolete = context.loadRun("a");
  vm.runInContext("selected = null; runRequest++", context);
  pending[2].reject(new Error("Old error")); await obsolete;
  assert.deepEqual(rendered, ["paused"]);
});

test("history preserves links on unchanged polls and ignores an obsolete response", async () => {
  const requests = [], list = {children: [], replaceChildren() { this.children = []; }, append(child) { this.children.push(child); }};
  const context = vm.createContext({historyRequest: 0, historyKey: "", selected: "a", currentRun: null, home: false, api: url => new Promise(resolve => requests.push({url, resolve})), $: () => list,
    inputLabel: request => request.input_path, document: {createElement: () => ({dataset: {}, children: [], append(...items) { this.children.push(...items); }, setAttribute() {}, addEventListener() {}})}});
  const source = fs.readFileSync(path.join(__dirname, "../sc_analyst/static/app.js"), "utf8");
  new vm.Script(source.slice(source.indexOf("async function refreshHistory("), source.indexOf("\nfunction renderRun("))).runInContext(context);
  const runs = [{id: "dataset", name: "counts", latest_id: "a", version_count: 2, created_at: "2026-11-25", status: "paused"}];
  const first = context.refreshHistory(); requests[0].resolve(runs); await first;
  const link = list.children[0];
  assert.equal(link.children[0].href, "/?run=a");
  const same = context.refreshHistory(); requests[1].resolve(runs); await same;
  assert.equal(list.children[0], link);
  assert.equal(requests[0].url, "/api/projects");
  const old = context.refreshHistory(), fresh = context.refreshHistory();
  requests[3].resolve(runs); await fresh;
  requests[2].resolve([]); await old;
  assert.equal(list.children[0], link);
  const metrics = context.refreshHistory(); requests[4].resolve([{...runs[0], completed: ["import", "metrics"]}]); await metrics;
  assert.equal(list.children[0].children[0].href, "/?run=a");
  const ready = context.refreshHistory(); requests[5].resolve([{...runs[0], completed: ["import", "metrics", "plan"]}]); await ready;
  assert.equal(list.children[0].children[0].href, "/qc/a");
});
