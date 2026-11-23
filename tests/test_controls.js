const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

function controls() {
  const fields = {};
  const element = () => ({value: "", children: [], append(item) { this.children.push(item); }, addEventListener() {}, dispatchEvent() {}});
  const context = vm.createContext({$: (id) => fields[id] ||= element(), document: {createElement: element}, Event: class {}});
  const filename = path.join(__dirname, "..", "sc_analyst", "static", "controls.js");
  new vm.Script(fs.readFileSync(filename, "utf8"), {filename}).runInContext(context);
  context.renderThresholdControls();
  const keys = vm.runInContext("Object.keys(qcFields)", context);
  for (const key of keys) context.$(key + "-mode").value = "off";
  context.$("mad-multiplier").value = "5";
  context.$("mad-transform").value = "log1p";
  return {context, fields, keys};
}

test("QC controls start with explicit Off options and need no model", () => {
  const {context, fields} = controls();
  assert.equal(fields.thresholds.children.length, 6);
  assert.ok(fields.thresholds.children.every((item) => /option value="off"/.test(item.innerHTML)));
  assert.ok(fields.thresholds.children.every((item) => !/local LLM|LLM decides/.test(item.innerHTML)));
  const settings = JSON.parse(JSON.stringify(context.thresholdSettings()));
  assert.equal(settings.disabled.length, 6);
  assert.equal(settings.adaptive.length, 0);
  assert.ok(Object.values(settings.thresholds).every((value) => value === null));
});

test("MAD population defaults per sample and preserves an explicit pooled choice", () => {
  const {context} = controls();
  assert.equal(context.thresholdSettings().mad_scope, "per_sample");
  context.$("mad-scope").value = "pooled";
  assert.equal(context.thresholdSettings().mad_scope, "pooled");
});

test("zero is a fixed value and adaptive rules do not become manual cutoffs", () => {
  const {context} = controls();
  context.$("min_counts-mode").value = "value";
  context.$("min_counts").value = "0";
  context.$("max_pct_mt-mode").value = "adaptive";
  const settings = JSON.parse(JSON.stringify(context.thresholdSettings()));
  assert.equal(settings.thresholds.min_counts, 0);
  assert.equal(settings.thresholds.max_pct_mt, null);
  assert.deepEqual(settings.adaptive, ["max_pct_mt"]);
  assert.ok(!settings.disabled.includes("min_counts"));
});

test("blank fixed values cannot silently turn into zero", () => {
  const {context} = controls();
  context.$("min_genes-mode").value = "value";
  assert.throws(() => context.thresholdSettings(), /Enter a value/);
});

test("doublet settings remain optional and score-only is distinct from removal", () => {
  const {context} = controls();
  assert.equal(context.thresholdSettings().doublets.mode, "off");
  context.$("doublet-mode").value = "score";
  context.$("doublet-batch").value = "library_id";
  context.$("doublet-rate").value = "0.07";
  context.$("doublet-threshold").value = "0.3";
  const settings = JSON.parse(JSON.stringify(context.thresholdSettings()));
  assert.deepEqual(settings.doublets, {mode: "score", batch_key: "library_id", expected_rate: 0.07, threshold: 0.3});
  context.$("doublet-mode").value = "remove";
  assert.equal(context.thresholdSettings().doublets.mode, "remove");
});

test("legacy unset Auto fields become visibly Off during revision editing", () => {
  const {context, keys} = controls();
  const thresholds = Object.fromEntries(keys.map((key) => [key, null]));
  thresholds.min_genes = 0;
  context.fillThresholdSettings({thresholds, disabled: [], model: "legacy-model"});
  assert.equal(context.$("min_genes-mode").value, "value");
  assert.equal(context.$("max_genes-mode").value, "off");
  context.fillThresholdSettings({thresholds, adaptive: ["max_genes"], mad_multiplier: 3, mad_transform: "identity"});
  assert.equal(context.$("max_genes-mode").value, "adaptive");
  assert.equal(context.$("mad-multiplier").value, 3);
});
