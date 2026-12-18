const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

function element() {
  return {textContent: "", innerHTML: "", dataset: {}, children: [], replaceChildren() { this.children = []; }, append(item) { this.children.push(item); }};
}

function savedRun() {
  return {id: "a".repeat(32), parent_id: null, status: "paused", stage: null,
    request: {input_path: "counts.csv", dataset_context: {species: "human", preparation: "whole_cell"}},
    completed: ["import", "metrics", "plan"], events: [], artifacts: [],
    decision: {requires_review: true, information_requests: [], rationales: [], attempts: []},
    resolved_thresholds: {samples: {a: {min_genes: null, max_genes: null, min_counts: null, max_counts: null, max_pct_mt: null}}, min_cells: null}};
}

function render(file, run, values = {}) {
  const filename = path.join(__dirname, "..", "sc_analyst", "static", file);
  const source = fs.readFileSync(filename, "utf8");
  new vm.Script(source, {filename});
  const start = source.indexOf("function renderRun(");
  const end = source.indexOf(file === "app.js" ? "\nasync function loadRun" : "\nfunction renderDistributions", start);
  assert.ok(start >= 0 && end > start);
  const fields = Object.fromEntries(Object.entries(values).map(([id, value]) => [id, {...element(), value}]));
  const context = vm.createContext({run, currentRun: null, submitting: false, settingsLoaded: false, revising: false, adviceBusy: false,
    stages: {import: "Import", metrics: "Metrics", plan: "Plan", preview: "Preview", export: "Export"},
    $: (id) => fields[id] ||= element(), number: (value) => String(value ?? ""),
    report: null, SetupFlow: {updateRun() {}}, ProjectHistory: {update() {}}, QCConsole: {selectRun() {}}, QCWorkspace: {update() {}}, QCReview: {updateRun() {}}, updateRecordControls() {}, fillThresholdSettings() {}, document: {createElement: element}});
  new vm.Script(source.slice(start, end), {filename}).runInContext(context);
  context.renderRun(run);
  return fields;
}

test("setup warns that continuing a no-filter saved policy retains every input", () => {
  const fields = render("app.js", savedRun());
  assert.equal(fields.resume.textContent, "Continue without filtering");
  assert.match(fields["progress-detail"].textContent, /Every input cell and gene is retained/);
  assert.match(fields["qc-summary"].textContent, /No filtering bounds are active/);
});

test("setup offers a QC report only after the QC rules checkpoint completes", () => {
  const run = savedRun();
  run.qc_engine_version = "qc_rules_v1";
  run.completed = ["import"];
  run.stage = "metrics";
  run.status = "running";
  let fields = render("app.js", run);
  assert.equal(fields["report-entry"].hidden, true);
  assert.equal(fields["qc-link"].href, "/");
  run.completed.push("metrics");
  run.stage = "plan";
  fields = render("app.js", run);
  assert.equal(fields["report-entry"].hidden, true);
  run.status = "paused";
  fields = render("app.js", run);
  assert.equal(fields.resume.textContent, "Build QC rules");
  assert.match(fields["progress-detail"].textContent, /report becomes available after Build QC rules/);
  run.completed.push("plan");
  fields = render("app.js", run);
  assert.equal(fields["report-entry"].hidden, false);
  assert.equal(fields["qc-link"].href, `/qc/${run.id}`);
});

test("QC review clearly labels an older all-null policy without new metadata", () => {
  const fields = render("qc.js", savedRun());
  assert.equal(fields.resume.textContent, "Continue without filtering");
  assert.match(fields["progress-detail"].textContent, /Continuing retains every input cell and gene/);
  assert.equal(fields["information-requests"].children.length, 0);
});

test("completed no-filter runs identify unchanged exports", () => {
  const run = savedRun();
  run.status = "completed";
  run.completed.push("preview", "export");
  const fields = render("qc.js", run);
  assert.match(fields["progress-detail"].textContent, /No filters were applied/);
  assert.equal(fields.resume.textContent, "Export unchanged counts");
});

test("legacy investigations without next steps are explicitly identified", () => {
  const run = savedRun();
  run.decision.rationales = [{method: "investigate", missing_information: []}];
  const fields = render("qc.js", run);
  assert.match(fields["information-requests"].children[0].textContent, /without a specific next step/);
});

test("an active numeric threshold is not mislabelled as no filtering", () => {
  const run = savedRun();
  run.resolved_thresholds.samples.a.min_genes = 2;
  const fields = render("qc.js", run);
  assert.equal(fields.resume.textContent, "Continue with saved policy");
  assert.doesNotMatch(fields["progress-detail"].textContent, /No QC filters will be applied/);
});

test("doublet-only removal is never described as retaining every input cell", () => {
  for (const file of ["app.js", "qc.js"]) {
    const run = savedRun();
    run.request.doublets = {mode: "remove"};
    const fields = render(file, run);
    assert.doesNotMatch(fields["progress-detail"].textContent, /retains every|Every input cell|No QC filters/);
    assert.notEqual(fields.resume.textContent, "Continue without filtering");
  }
});

test("unfinished legacy Auto runs require an explicit revision", () => {
  const run = savedRun();
  run.completed = ["import", "metrics"];
  run.decision = null;
  delete run.resolved_thresholds;
  for (const file of ["app.js", "qc.js"]) {
    const fields = render(file, run);
    assert.equal(fields.resume.disabled, true);
    assert.equal(fields.resume.textContent, "Create revision to choose filters");
  }
});

test("model-free QC keeps preview controls available without an adviser", () => {
  const run = savedRun();
  run.qc_engine_version = "qc_rules_v1";
  run.decision.engine = "qc_rules_v1";
  const fields = render("qc.js", run);
  assert.equal(fields["preview-settings"].disabled, false);
  assert.equal(fields["ask-advice"].disabled, true);
  assert.match(fields["model-details"].textContent, /no model inference/);
});

test("optional chat does not block analysis controls or imply analysis changes", () => {
  const run = savedRun();
  run.qc_engine_version = "qc_rules_v1";
  run.status = "running";
  run.stage = "preview";
  const fields = render("qc.js", run, {"advice-model": "local", "sample-select": "a"});
  assert.equal(fields["ask-advice"].disabled, false);
  assert.equal(fields.pause.disabled, false);
  assert.equal(fields["preview-settings"].disabled, true);
});

test("empty previews require a revision before export", () => {
  const run = savedRun();
  run.qc_engine_version = "qc_rules_v1";
  run.completed.push("preview");
  run.preview = {empty_result: true};
  run.resolved_thresholds.samples.a.min_genes = 99;
  for (const file of ["app.js", "qc.js"]) {
    const fields = render(file, run);
    assert.equal(fields.resume.disabled, true);
    assert.equal(fields.resume.textContent, "Revise filters before exporting");
    assert.match(fields["progress-detail"].textContent, /no cells or genes/);
  }
});
