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
