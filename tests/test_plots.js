const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const filename = path.join(__dirname, "..", "sc_analyst", "static", "plots.js");
const context = vm.createContext({});
new vm.Script(fs.readFileSync(filename, "utf8"), {filename}).runInContext(context);
const plots = vm.runInContext("QCPlots", context);
const plain = (value) => JSON.parse(JSON.stringify(value));

test("combined threshold lines show common values without averaging sample exceptions", () => {
  assert.deepEqual(plain(plots.commonThresholds({a: {min_counts: 10, max_counts: 100, max_pct_mt: null}, b: {min_counts: 10, max_counts: 200, max_pct_mt: null}})), {min_counts: 10, max_counts: null, max_pct_mt: null});
  assert.deepEqual(plain(plots.commonThresholds({})), {});
  assert.deepEqual(plain(plots.commonThresholds({a: {min_counts: 0}})), {min_counts: 0});
});

test("zoom preserves the anchor and leaves source data bounds unchanged", () => {
  const domain = {x: [0, 100], y: [0, 200]};
  const view = plots.zoomView(domain, domain, 2, {x: .5, y: .5});
  assert.deepEqual(plain(view), {x: [25, 75], y: [50, 150]});
  assert.deepEqual(domain, {x: [0, 100], y: [0, 200]});
  assert.deepEqual(plain(plots.zoomView(view, domain, .5)), domain);
});

test("pan keeps a zoomed viewport within the actual data domain", () => {
  const domain = {x: [0, 100], y: [0, 100]};
  const view = {x: [25, 75], y: [25, 75]};
  assert.deepEqual(plain(plots.panView(view, domain, -1000, 1000)), {x: [0, 50], y: [50, 100]});
  assert.deepEqual(view, {x: [25, 75], y: [25, 75]});
});

test("repeated zoom cannot create an empty or out-of-domain viewport", () => {
  const domain = {x: [0, 1], y: [0, 1]};
  let view = domain;
  for (let index = 0; index < 30; index++) view = plots.zoomView(view, domain, 10, {x: 0, y: 1});
  assert.ok(view.x[1] > view.x[0]);
  assert.ok(view.y[1] > view.y[0]);
  assert.ok(view.x[0] >= 0 && view.x[1] <= 1);
  assert.ok(view.y[0] >= 0 && view.y[1] <= 1);
});
