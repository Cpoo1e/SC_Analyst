const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

function loader() {
  const source = fs.readFileSync(path.join(__dirname, "..", "sc_analyst", "static", "qc.js"), "utf8");
  const start = source.indexOf("async function loadGeneProfile(");
  const end = source.indexOf("\nfunction renderGeneProfile(", start);
  const requests = [], fields = {};
  const context = vm.createContext({URLSearchParams, runId: "a".repeat(32), run: {completed: ["metrics"]}, selectedGene: {id: "g001"}, geneRequest: 0, currentGeneProfile: null,
    $: (id) => fields[id] ||= {value: id === "sample-select" ? "sample_1" : "all"},
    api: (url) => new Promise((resolve, reject) => requests.push({url, resolve, reject})),
    renderGeneProfile() {}, renderPins() {}});
  new vm.Script(source.slice(start, end)).runInContext(context);
  return {context, requests, fields};
}

test("a slow older gene response cannot replace a newer selection", async () => {
  const {context, requests} = loader();
  const first = context.loadGeneProfile();
  context.selectedGene = {id: "g002"};
  const second = context.loadGeneProfile();
  requests[1].resolve({gene: {id: "g002", symbol: "NEW"}});
  await second;
  requests[0].resolve({gene: {id: "g001", symbol: "OLD"}});
  await first;
  assert.equal(context.currentGeneProfile.gene.id, "g002");
  assert.equal(context.selectedGene.id, "g002");
});

test("an obsolete request failure does not overwrite the current gene status", async () => {
  const {context, requests, fields} = loader();
  const first = context.loadGeneProfile();
  context.selectedGene = {id: "g002"};
  const second = context.loadGeneProfile();
  requests[1].resolve({gene: {id: "g002", symbol: "NEW"}});
  await second;
  const status = fields["gene-status"].textContent;
  requests[0].reject(new Error("Old request failed"));
  await first;
  assert.equal(fields["gene-status"].textContent, status);
});

test("clickable gene labels escape HTML and attribute text", () => {
  const source = fs.readFileSync(path.join(__dirname, "..", "sc_analyst", "static", "qc.js"), "utf8");
  const escapeStart = source.indexOf("const escapeHtml =");
  const escapeEnd = source.indexOf("\nconst number =", escapeStart);
  const start = source.indexOf("function table(");
  const end = source.indexOf("\nfunction mountHistogram(", start);
  const context = vm.createContext({empty: () => ""});
  new vm.Script(source.slice(escapeStart, escapeEnd) + "\n" + source.slice(start, end)).runInContext(context);
  const output = context.table(["Gene"], [[{gene: 'g" onclick="bad', text: "<script>bad</script>"}]]);
  assert.ok(output.includes("&quot;"));
  assert.ok(output.includes("&lt;script&gt;"));
  assert.ok(!output.includes("<script>"));
  assert.ok(!output.includes('data-gene-id="g" onclick='));
});
