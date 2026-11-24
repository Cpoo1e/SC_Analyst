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
      setAttribute() {}, focus() {}, scrollIntoView() {}};
  }
  const get = id => fields[id] ||= element();
  const context = vm.createContext({document: {getElementById: get, createElement: element, dispatchEvent() {}}, Option: class { constructor(text, value) { this.text = text; this.value = value; } }, Event: class { constructor(type) { this.type = type; } }, structuredClone, qcFields: {min_genes: "Minimum genes", max_genes: "Maximum genes", min_counts: "Minimum counts", max_counts: "Maximum counts", max_pct_mt: "Maximum mitochondrial %", min_cells_per_gene: "Gene prevalence"}});
  new vm.Script(fs.readFileSync(path.join(__dirname, "../sc_analyst/static/inputs.js"), "utf8")).runInContext(context);
  const inputs = vm.runInContext("SampleInputs", context);
  const set = (id, value) => { get(id).value = value; get(id).dispatchEvent({type: id.startsWith("sample-rule-") || id === "sample-edit-select" ? "change" : "input"}); };
  const plain = value => JSON.parse(JSON.stringify(value));
  return {fields, get, inputs, set, plain};
}

test("one annotated matrix keeps its existing labels and saved per-sample exceptions", () => {
  const {inputs, plain} = sampleEditor();
  inputs.fill({input_path: "annotated.h5ad", metadata_path: "labels.csv", counts_layer: "counts", sample_overrides: {donor_1: {max_pct_mt: 12}}});
  assert.deepEqual(plain(inputs.settings()), {input_path: "annotated.h5ad", inputs: [], metadata_path: "labels.csv", counts_layer: "counts", sample_overrides: {donor_1: {max_pct_mt: 12}}});
});

test("switching the single sample editor preserves independent metadata and exceptions", () => {
  const {inputs, get, set, plain} = sampleEditor();
  inputs.add([{sample_id: "A", input_path: "A.csv"}, {sample_id: "B", input_path: "B.csv"}]);
  set("metadata-path", "A-labels.csv"); set("sample-rule-max_pct_mt", "value"); set("sample-value-max_pct_mt", "18");
  set("sample-edit-select", get("sample-edit-select").children[1].value);
  set("sample-donor", "donor_B"); set("sample-rule-min_genes", "off");
  set("sample-edit-select", get("sample-edit-select").children[0].value);
  assert.equal(get("metadata-path").value, "A-labels.csv");
  assert.equal(get("sample-value-max_pct_mt").value, "18");
  const settings = plain(inputs.settings());
  assert.deepEqual(settings.sample_overrides, {A: {max_pct_mt: 18}, B: {min_genes: null}});
  assert.equal(settings.inputs[1].donor, "donor_B");
});

test("deselecting and reselecting samples keeps their edits without sending inactive exceptions", () => {
  const {inputs, get, set, plain} = sampleEditor();
  inputs.add([{sample_id: "A", input_path: "A.csv"}, {sample_id: "B", input_path: "B.csv"}]);
  set("sample-rule-max_counts", "value"); set("sample-value-max_counts", "5000");
  let checkbox = get("sample-input-list").children[0].children[0]; checkbox.checked = false; checkbox.dispatchEvent({type: "change"});
  assert.deepEqual(plain(inputs.settings()).inputs.map(input => input.sample_id), ["B"]);
  assert.deepEqual(plain(inputs.settings()).sample_overrides, {});
  checkbox = get("sample-input-list").children[0].children[0]; checkbox.checked = true; checkbox.dispatchEvent({type: "change"});
  assert.deepEqual(plain(inputs.settings()).sample_overrides, {A: {max_counts: 5000}});
});

test("blank numeric exceptions cannot turn into zero when another sample is selected", () => {
  const {inputs, get, set, plain} = sampleEditor();
  inputs.add([{sample_id: "A", input_path: "A.csv"}, {sample_id: "B", input_path: "B.csv"}]);
  set("sample-rule-min_counts", "value");
  set("sample-edit-select", get("sample-edit-select").children[1].value);
  assert.throws(() => inputs.settings(), /valid minimum counts for A/);
  set("sample-edit-select", get("sample-edit-select").children[0].value); set("sample-value-min_counts", "0");
  assert.equal(plain(inputs.settings()).sample_overrides.A.min_counts, 0);
});

test("adding the same prepared matrix again does not duplicate samples or reset overrides", () => {
  const {inputs, set, plain} = sampleEditor();
  inputs.add([{sample_id: "A", input_path: "A.csv"}, {sample_id: "B", input_path: "B.csv"}]);
  set("sample-rule-max_pct_mt", "adaptive");
  inputs.add([{sample_id: "A", input_path: "A.csv"}]);
  const settings = plain(inputs.settings());
  assert.equal(settings.inputs.length, 2);
  assert.equal(settings.sample_overrides.A.max_pct_mt, "adaptive");
});
