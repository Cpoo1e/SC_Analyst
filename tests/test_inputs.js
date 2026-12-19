const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

test("literal sample IDs and repeated input paths keep the correct overrides", () => {
  const {inputs, plain} = sampleEditor();
  inputs.add([{sample_id: "constructor", input_path: "a.csv"}, {sample_id: "__proto__", input_path: "b.csv"}, {sample_id: "again", input_path: "a.csv"}]);
  const initial = plain(inputs.settings());
  assert.deepEqual(initial.inputs.map(item => item.sample_id), ["constructor", "__proto__"]);
  inputs.fill({...initial, sample_overrides: {["__proto__"]: {min_genes: 12}}});
  assert.deepEqual(plain(inputs.settings()).sample_overrides, {["__proto__"]: {min_genes: 12}});
});

function sampleEditor(confirm = () => true) {
  const fields = {}, messages = [];
  function element() {
    return {children: [], dataset: {}, attributes: {}, events: {}, classList: {toggle() {}}, checked: false, hidden: false, scrollTop: 0, _value: "",
      get value() { return this._value; }, set value(value) { this._value = String(value ?? ""); },
      set id(value) { fields[value] = this; },
      append(...items) { this.children.push(...items); }, add(item) { this.children.push(item); }, replaceChildren(...items) { this.children = items; },
      addEventListener(name, handler) { this.events[name] = handler; }, dispatchEvent(event) { this.events[event.type]?.(event); },
      setAttribute(name, value) { this.attributes[name] = value; }, focus() {}, scrollIntoView() {}, reportValidity() { return this.value.trim() !== ""; }};
  }
  const get = id => fields[id] ||= element();
  const context = vm.createContext({QCConsole: {recordSetup: message => messages.push(message)}, document: {getElementById: get, createElement: element, dispatchEvent() {}}, Option: class { constructor(text, value) { this.text = text; this.value = value; } }, Event: class { constructor(type) { this.type = type; } }, structuredClone, qcFields: {min_genes: "Minimum genes", max_genes: "Maximum genes", min_counts: "Minimum counts", max_counts: "Maximum counts", max_pct_mt: "Maximum mitochondrial %", min_cells_per_gene: "Gene prevalence"}});
  context.window = {confirm};
  new vm.Script(fs.readFileSync(path.join(__dirname, "../sc_analyst/static/inputs.js"), "utf8")).runInContext(context);
  const inputs = vm.runInContext("SampleInputs", context);
  const set = (id, value) => { get(id).value = value; get(id).dispatchEvent({type: ["sample-exception-rule", "sample-exception-mode", "sample-edit-select", "input-sample-select"].includes(id) ? "change" : "input"}); };
  const commit = () => get("sample-exception-draft").dispatchEvent({type: "submit", preventDefault() {}});
  const add = (rule, mode, value = "") => { set("sample-exception-rule", rule); set("sample-exception-mode", mode); set("sample-exception-value", value); commit(); };
  const plain = value => JSON.parse(JSON.stringify(value));
  return {fields, get, inputs, set, plain, commit, add, messages};
}

test("one annotated matrix keeps its existing labels and saved per-sample exceptions", () => {
  const {inputs, plain} = sampleEditor();
  inputs.fill({input_path: "annotated.h5ad", metadata_path: "labels.csv", counts_layer: "counts", sample_overrides: {donor_1: {max_pct_mt: 12}}});
  assert.deepEqual(plain(inputs.settings()), {input_path: "annotated.h5ad", inputs: [], metadata_path: "labels.csv", counts_layer: "counts", sample_overrides: {donor_1: {max_pct_mt: 12}}});
});

test("cancelling a change of labels, inputs or metadata preserves saved embedded exceptions", () => {
  const prompts = [];
  const {inputs, get, plain, set, messages} = sampleEditor(text => { prompts.push(text); return false; });
  inputs.fill({input_path: "A.h5ad", sample_overrides: {A: {max_pct_mt: 12}, B: {min_counts: null}}});
  const before = plain(inputs.settings());
  inputs.add([{input_path: "A.h5ad"}]);
  assert.equal(prompts.length, 0);
  get("preserve-sample-labels").checked = false;
  get("preserve-sample-labels").dispatchEvent({type: "change"});
  assert.equal(get("preserve-sample-labels").checked, true);
  get("add-sample-input").dispatchEvent({type: "click"});
  assert.equal(inputs.add([{input_path: "B.csv"}]), false);
  set("input-path", "new.h5ad");
  set("metadata-path", "new.csv");
  assert.equal(prompts.length, 5);
  assert.match(prompts[0], /2 QC/);
  assert.deepEqual(plain(inputs.settings()), before);
  assert.equal(messages.length, 0);
});

test("confirmed change to assigned IDs cannot restore discarded embedded rules", () => {
  const {inputs, get, plain, messages} = sampleEditor();
  inputs.fill({input_path: "A.h5ad", sample_overrides: {A: {max_pct_mt: 12}}});
  assert.equal(inputs.add([{input_path: "B.csv"}]), true);
  assert.deepEqual(plain(inputs.settings()).sample_overrides, {});
  assert.match(messages[0], /Removed exception for A/);
  get("remove-sample-input").dispatchEvent({type: "click"});
  get("preserve-sample-labels").checked = true;
  get("preserve-sample-labels").dispatchEvent({type: "change"});
  assert.deepEqual(plain(inputs.settings()).sample_overrides, {});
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
  assert.equal(get("sample-exceptions").open, false);
  assert.equal(get("sample-metadata-options").open, false);
  const settings = plain(inputs.settings());
  assert.deepEqual(settings.sample_overrides, {A: {max_pct_mt: 18}, B: {min_genes: null}});
  assert.equal(settings.inputs[1].donor, "donor_B");
});

test("Data and QC sample selectors share edits without losing sample metadata", () => {
  const {inputs, get, set, plain} = sampleEditor();
  inputs.add([{sample_id: "A", input_path: "A.csv"}, {sample_id: "B", input_path: "B.csv"}]);
  set("metadata-path", "A-labels.csv");
  set("input-sample-select", get("input-sample-select").children[1].value);
  assert.equal(get("sample-edit-select").value, get("input-sample-select").value);
  assert.equal(get("sample-metadata-options").open, true);
  set("sample-donor", "donor_B");
  set("sample-edit-select", get("sample-edit-select").children[0].value);
  assert.equal(get("metadata-path").value, "A-labels.csv");
  assert.equal(plain(inputs.settings()).inputs[1].donor, "donor_B");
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
  assert.equal(get("all-sample-exceptions").children.length, 1);
  const remove = get("all-sample-exceptions").children[0].children[1].children[1];
  remove.dispatchEvent({type: "click"});
  assert.deepEqual(plain(inputs.settings()).sample_overrides, {});
});

test("QC options and review share exceptions and Edit requires Add to commit a replacement", () => {
  const {inputs, get, set, plain, add, commit} = sampleEditor();
  inputs.add([{sample_id: "A", input_path: "A.csv"}, {sample_id: "B", input_path: "B.csv"}]);
  add("max_pct_mt", "value", "18");
  set("sample-edit-select", get("sample-edit-select").children[1].value);
  add("min_genes", "off");
  assert.equal(get("qc-option-exception-review").hidden, false);
  assert.equal(get("qc-option-exceptions").children.length, 2);
  get("qc-option-exceptions").children[0].children[1].children[0].dispatchEvent({type: "click"});
  assert.equal(get("sample-exception-rule").value, "max_pct_mt");
  assert.equal(get("sample-exception-value").value, "18");
  assert.equal(get("sample-exceptions").open, true);
  set("sample-exception-value", "12");
  assert.equal(plain(inputs.settings()).sample_overrides.A.max_pct_mt, 18);
  commit();
  assert.equal(plain(inputs.settings()).sample_overrides.A.max_pct_mt, 12);
  assert.match(get("qc-option-exceptions").children[0].children[0].children[1].textContent, /12%/);
  assert.match(get("all-sample-exceptions").children[0].children[0].children[1].textContent, /12%/);
  get("qc-option-exceptions").children[1].children[1].children[1].dispatchEvent({type: "click"});
  assert.deepEqual(plain(inputs.settings()).sample_overrides, {A: {max_pct_mt: 12}});
  assert.equal(get("exception-review-count").textContent, "1 active");
});

test("exception drafts have a separate form so incomplete drafts cannot block starting QC", () => {
  const html = fs.readFileSync(path.join(__dirname, "../sc_analyst/static/index.html"), "utf8");
  assert.doesNotMatch(html, /id="shared-qc-filters"[^>]*\bopen\b/);
  assert.doesNotMatch(html, /id="sample-exceptions"[^>]*\bopen\b/);
  assert.ok(html.indexOf('id="shared-qc-filters"') < html.indexOf('id="sample-exceptions"'));
  assert.ok(html.indexOf('id="exception-review"') < html.indexOf('id="run-button"'));
  assert.ok(html.indexOf('id="setup-review"') < html.indexOf('id="exception-review"'));
  assert.match(html, /id="sample-exception-value"[^>]*form="sample-exception-draft"/);
  assert.match(html, /<form id="sample-exception-draft"><\/form>/);
});

test("review lists every sample and X removes another sample's exception without switching editors", () => {
  const {inputs, get, set, add, plain, messages} = sampleEditor();
  inputs.add([{sample_id: "A", input_path: "A.csv"}, {sample_id: "B", input_path: "B.csv"}]);
  add("max_pct_mt", "value", "18");
  set("sample-edit-select", get("sample-edit-select").children[1].value);
  add("min_genes", "off");
  const rows = get("all-sample-exceptions").children;
  assert.equal(rows.length, 2);
  assert.equal(rows[0].children[0].children[0].textContent, "A");
  assert.equal(rows[1].children[0].children[0].textContent, "B");
  assert.equal(rows[0].children[1].children[1].textContent, "×");
  assert.match(rows[0].children[1].children[1].attributes["aria-label"], /Remove .* for A/);
  rows[0].children[1].children[1].dispatchEvent({type: "click"});
  assert.deepEqual(plain(inputs.settings()).sample_overrides, {B: {min_genes: null}});
  assert.match(messages.at(-1), /Removed exception for A.*18%/);
  assert.equal(get("exception-review-count").textContent, "1 active");
});

test("review marks deselected samples as inactive while preserving and allowing removal of their rules", () => {
  const {inputs, get, add, plain} = sampleEditor();
  inputs.add([{sample_id: "A", input_path: "A.csv"}, {sample_id: "B", input_path: "B.csv"}]);
  add("max_counts", "adaptive");
  const checkbox = get("sample-input-list").children[0].children[0]; checkbox.checked = false; checkbox.dispatchEvent({type: "change"});
  const row = get("all-sample-exceptions").children[0];
  assert.match(row.children[0].children[0].textContent, /A.*Not selected/);
  assert.equal(get("exception-review-count").textContent, "0 active · 1 not selected");
  assert.deepEqual(plain(inputs.settings()).sample_overrides, {});
  row.children[1].children[1].dispatchEvent({type: "click"});
  const reselect = get("sample-input-list").children[0].children[0]; reselect.checked = true; reselect.dispatchEvent({type: "change"});
  assert.deepEqual(plain(inputs.settings()).sample_overrides, {});
});

test("console records committed changes once, including replacement, reset and source removal", () => {
  const {inputs, get, set, add, commit, messages} = sampleEditor();
  inputs.add([{sample_id: "A", input_path: "A.csv"}, {sample_id: "B", input_path: "B.csv"}]);
  set("sample-exception-rule", "max_pct_mt"); set("sample-exception-value", ""); commit();
  assert.equal(messages.length, 0);
  add("max_pct_mt", "value", "18"); add("max_pct_mt", "value", "18");
  assert.equal(messages.length, 1);
  add("max_pct_mt", "value", "12"); add("min_genes", "off");
  assert.match(messages[1], /Replaced exception for A.*12%/);
  assert.match(messages[2], /Added exception for A.*Off for this sample/);
  get("reset-sample-exceptions").dispatchEvent({type: "click"});
  assert.equal(messages.filter(text => text.startsWith("Removed")).length, 2);
  add("max_counts", "adaptive");
  get("remove-sample-input").dispatchEvent({type: "click"});
  assert.match(messages.at(-1), /Removed exception for A.*MAD within this sample/);
});

test("saved annotated-matrix exceptions appear in review and can be removed without resurrecting", () => {
  const {inputs, get, set, plain, messages} = sampleEditor();
  inputs.fill({input_path: "annotated.h5ad", sample_overrides: {sample_1: {max_pct_mt: 12}, donor_B: {min_genes: null}}});
  assert.equal(messages.length, 0);
  assert.equal(get("all-sample-exceptions").children.length, 2);
  get("all-sample-exceptions").children[0].children[1].children[1].dispatchEvent({type: "click"});
  assert.deepEqual(plain(inputs.settings()).sample_overrides, {donor_B: {min_genes: null}});
  get("preserve-sample-labels").checked = false;
  get("preserve-sample-labels").dispatchEvent({type: "change"});
  set("sample-id", "sample_1");
  assert.deepEqual(plain(inputs.settings()).sample_overrides, {});
});

test("removing a saved source exception cannot restore it when switching to embedded labels", () => {
  const {inputs, get, plain} = sampleEditor();
  inputs.fill({inputs: [{sample_id: "A", capture_id: "A", input_path: "A.h5ad"}], sample_overrides: {A: {max_pct_mt: 12}}});
  get("all-sample-exceptions").children[0].children[1].children[1].dispatchEvent({type: "click"});
  get("preserve-sample-labels").checked = true;
  get("preserve-sample-labels").dispatchEvent({type: "change"});
  assert.deepEqual(plain(inputs.settings()).sample_overrides, {});
});

test("choosing a local matrix closes setup details again after the path is supplied", () => {
  const {get, set, inputs} = sampleEditor();
  get("sample-exceptions").open = get("sample-metadata-options").open = true;
  set("input-path", "counts.csv");
  assert.equal(inputs.settings().input_path, "counts.csv");
  assert.equal(get("sample-exceptions").open, true);
  assert.equal(get("sample-metadata-options").open, false);
});

test("typing a local path leaves the editor open so the path can be completed", () => {
  const {get} = sampleEditor();
  get("sample-exceptions").open = get("sample-metadata-options").open = true;
  get("input-path").value = "c";
  get("input-path").dispatchEvent({type: "input", inputType: "insertText"});
  assert.equal(get("sample-exceptions").open, true);
  assert.equal(get("sample-metadata-options").open, true);
});
