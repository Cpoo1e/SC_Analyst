const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

function element() {
  return {textContent: "", innerHTML: "", children: [], replaceChildren() { this.children = []; }, append(item) { this.children.push(item); }};
}

function savedRun() {
  return {id: "a".repeat(32), parent_id: null, status: "paused", stage: null,
    request: {input_path: "counts.csv", dataset_context: {species: "human", preparation: "whole_cell"}},
    completed: ["import", "metrics", "plan"], events: [], artifacts: [],
    decision: {requires_review: true, information_requests: [], rationales: [], attempts: []},
    resolved_thresholds: {samples: {a: {min_genes: null, max_genes: null, min_counts: null, max_counts: null, max_pct_mt: null}}, min_cells: null}};
}

function render(file, run) {
  const filename = path.join(__dirname, "..", "sc_analyst", "static", file);
  const source = fs.readFileSync(filename, "utf8");
  new vm.Script(source, {filename});
  const start = source.indexOf("function renderRun(");
  const end = source.indexOf(file === "app.js" ? "\nasync function loadRun" : "\nfunction renderDistributions", start);
  assert.ok(start >= 0 && end > start);
  const fields = {};
  const context = vm.createContext({run, currentRun: null, submitting: false,
    stages: {import: "Import", metrics: "Metrics", plan: "Plan", preview: "Preview", export: "Export"},
    $: (id) => fields[id] ||= element(), number: (value) => String(value ?? ""),
    updateRecordControls() {}, document: {createElement: element}});
  new vm.Script(source.slice(start, end), {filename}).runInContext(context);
  context.renderRun(run);
  return fields;
}

test("setup warns that continuing a no-filter saved policy retains every input", () => {
  const fields = render("app.js", savedRun());
  assert.equal(fields.resume.textContent, "Continue without filtering");
  assert.match(fields["progress-detail"].textContent, /Every input cell and gene is retained/);
  assert.match(fields["qc-summary"].textContent, /No filtering thresholds selected/);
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
  assert.doesNotMatch(fields["progress-detail"].textContent, /No QC filters were selected/);
});
