const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

function sampleEditor() {
  const fields = {};
  function element() {
    return {children: [], dataset: {}, events: {}, classList: {toggle() {}}, checked: false, hidden: false, scrollTop: 0, _value: "",
      get value() { return this._value; }, set value(value) { this._value = String(value ?? ""); },
      set id(value) { fields[value] = this; },
      append(...items) { this.children.push(...items); }, add(item) { this.children.push(item); }, replaceChildren(...items) { this.children = items; },
      addEventListener(name, handler) { this.events[name] = handler; }, dispatchEvent(event) { this.events[event.type]?.(event); },
      setAttribute() {}, focus() {}, scrollIntoView() {}, reportValidity() { return this.value.trim() !== ""; }};
  }
  const get = id => fields[id] ||= element();
  const context = vm.createContext({document: {getElementById: get, createElement: element, dispatchEvent() {}}, Option: class { constructor(text, value) { this.text = text; this.value = value; } }, Event: class { constructor(type) { this.type = type; } }, structuredClone, qcFields: {min_genes: "Minimum genes", max_genes: "Maximum genes", min_counts: "Minimum counts", max_counts: "Maximum counts", max_pct_mt: "Maximum mitochondrial %", min_cells_per_gene: "Gene prevalence"}});
  new vm.Script(fs.readFileSync(path.join(__dirname, "../sc_analyst/static/inputs.js"), "utf8")).runInContext(context);
  const inputs = vm.runInContext("SampleInputs", context);
  const set = (id, value) => { get(id).value = value; get(id).dispatchEvent({type: ["sample-exception-rule", "sample-exception-mode", "sample-edit-select"].includes(id) ? "change" : "input"}); };
  const commit = () => get("sample-exception-draft").dispatchEvent({type: "submit", preventDefault() {}});
  const add = (rule, mode, value = "") => { set("sample-exception-rule", rule); set("sample-exception-mode", mode); set("sample-exception-value", value); commit(); };
  const plain = value => JSON.parse(JSON.stringify(value));
  return {fields, get, inputs, set, plain, commit, add};
}

test("one annotated matrix keeps its existing labels and saved per-sample exceptions", () => {
  const {inputs, plain} = sampleEditor();
  inputs.fill({input_path: "annotated.h5ad", metadata_path: "labels.csv", counts_layer: "counts", sample_overrides: {donor_1: {max_pct_mt: 12}}});
  assert.deepEqual(plain(inputs.settings()), {input_path: "annotated.h5ad", inputs: [], metadata_path: "labels.csv", counts_layer: "counts", sample_overrides: {donor_1: {max_pct_mt: 12}}});
});

test("switching the single sample editor preserves independent metadata and exceptions", () => {
  const {inputs, get, set, plain, add} = sampleEditor();
  inputs.add([{sample_id: "A", input_path: "A.csv"}, {sample_id: "B", input_path: "B.csv"}]);
  set("metadata-path", "A-labels.csv"); add("max_pct_mt", "value", "18");
  set("sample-edit-select", get("sample-edit-select").children[1].value);
  set("sample-donor", "donor_B"); add("min_genes", "off");
  set("sample-edit-select", get("sample-edit-select").children[0].value);
  assert.equal(get("metadata-path").value, "A-labels.csv");
  assert.equal(get("sample-exception-value").value, "18");
  assert.equal(get("sample-exceptions").open, true);
  assert.equal(get("sample-metadata-options").open, false);
  const settings = plain(inputs.settings());
  assert.deepEqual(settings.sample_overrides, {A: {max_pct_mt: 18}, B: {min_genes: null}});
  assert.equal(settings.inputs[1].donor, "donor_B");
});

test("deselecting and reselecting samples keeps their edits without sending inactive exceptions", () => {
  const {inputs, get, plain, add} = sampleEditor();
  inputs.add([{sample_id: "A", input_path: "A.csv"}, {sample_id: "B", input_path: "B.csv"}]);
  add("max_counts", "value", "5000");
  let checkbox = get("sample-input-list").children[0].children[0]; checkbox.checked = false; checkbox.dispatchEvent({type: "change"});
  assert.deepEqual(plain(inputs.settings()).inputs.map(input => input.sample_id), ["B"]);
  assert.deepEqual(plain(inputs.settings()).sample_overrides, {});
  checkbox = get("sample-input-list").children[0].children[0]; checkbox.checked = true; checkbox.dispatchEvent({type: "change"});
  assert.deepEqual(plain(inputs.settings()).sample_overrides, {A: {max_counts: 5000}});
});

test("draft exceptions are not applied until Add, including after switching samples", () => {
  const {inputs, get, set, plain, commit} = sampleEditor();
  inputs.add([{sample_id: "A", input_path: "A.csv"}, {sample_id: "B", input_path: "B.csv"}]);
  set("sample-exception-rule", "min_counts"); set("sample-exception-value", "15");
  assert.deepEqual(plain(inputs.settings()).sample_overrides, {});
  set("sample-edit-select", get("sample-edit-select").children[1].value);
  assert.deepEqual(plain(inputs.settings()).sample_overrides, {});
  set("sample-edit-select", get("sample-edit-select").children[0].value);
  assert.equal(get("sample-exception-value").value, "15");
  set("sample-exception-value", ""); commit();
  assert.deepEqual(plain(inputs.settings()).sample_overrides, {});
  set("sample-exception-value", "0"); commit();
  assert.equal(plain(inputs.settings()).sample_overrides.A.min_counts, 0);
});

test("adding the same prepared matrix again does not duplicate samples or reset overrides", () => {
  const {inputs, add, plain} = sampleEditor();
  inputs.add([{sample_id: "A", input_path: "A.csv"}, {sample_id: "B", input_path: "B.csv"}]);
  add("max_pct_mt", "adaptive");
  inputs.add([{sample_id: "A", input_path: "A.csv"}]);
  const settings = plain(inputs.settings());
  assert.equal(settings.inputs.length, 2);
  assert.equal(settings.sample_overrides.A.max_pct_mt, "adaptive");
});

test("added exceptions can be replaced and removed without duplicate active rules", () => {
  const {inputs, get, plain, add} = sampleEditor();
  inputs.add([{sample_id: "A", input_path: "A.csv"}, {sample_id: "B", input_path: "B.csv"}]);
  add("max_pct_mt", "value", "18"); add("max_pct_mt", "value", "12");
  assert.deepEqual(plain(inputs.settings()).sample_overrides, {A: {max_pct_mt: 12}});
  assert.equal(get("sample-added-exceptions").children.length, 1);
  const remove = get("sample-added-exceptions").children[0].children[1];
  remove.dispatchEvent({type: "click"});
  assert.deepEqual(plain(inputs.settings()).sample_overrides, {});
});

test("exception drafts have a separate form so incomplete drafts cannot block starting QC", () => {
  const html = fs.readFileSync(path.join(__dirname, "../sc_analyst/static/index.html"), "utf8");
  assert.match(html, /id="sample-exceptions" open/);
  assert.match(html, /id="sample-exception-value"[^>]*form="sample-exception-draft"/);
  assert.match(html, /<form id="sample-exception-draft"><\/form>/);
});
