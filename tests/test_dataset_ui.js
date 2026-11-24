const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

function fileGroups(files) {
  const source = fs.readFileSync(path.join(__dirname, "../sc_analyst/static/datasets.js"), "utf8");
  const context = vm.createContext({});
  new vm.Script(source.slice(source.indexOf("function groupDatasetFiles("), source.indexOf("\nfunction datasetStep("))).runInContext(context);
  return JSON.parse(JSON.stringify(context.groupDatasetFiles(files)));
}

test("one 10x checkbox includes its exact matrix, barcode and feature file IDs", () => {
  const file = (id, name) => ({id, name, selectable: true, size: 10, kind: "Counts"});
  const groups = fileGroups([file("b", "sample_barcodes.tsv.gz"), file("f", "sample_features.tsv.gz"), file("m", "sample_matrix.mtx.gz"), file("o", "other.csv")]);
  assert.equal(groups.length, 2);
  assert.deepEqual(groups[0].files.map(item => item.id), ["m", "b", "f"]);
  assert.equal(groups[0].size, 30);
  assert.equal(groups[1].name, "other.csv");
});

test("incomplete or ambiguous 10x companions remain explicit individual choices", () => {
  const file = (id, name) => ({id, name, selectable: true, size: null, kind: "Counts"});
  const groups = fileGroups([file("m", "matrix.mtx"), file("b", "barcodes.tsv"), file("b2", "barcodes.tsv.gz"), file("f", "features.tsv")]);
  assert.equal(groups.length, 4);
  assert.ok(groups.every(group => group.files.length === 1));
});

function downloads() {
  const source = fs.readFileSync(path.join(__dirname, "..", "sc_analyst", "static", "datasets.js"), "utf8");
  const start = source.indexOf("async function pollDatasetDownload()");
  const end = source.indexOf("\nasync function restoreDatasetDownloads", start);
  const requests = [], rendered = [], fields = {}, scheduled = [];
  const context = vm.createContext({datasetTransfer: {id: "older", status: "downloading"}, datasetTimer: null, datasetPollVersion: 0,
    clearTimeout() {}, setTimeout: callback => scheduled.push(callback),
    api: url => new Promise((resolve, reject) => requests.push({url, resolve, reject})),
    renderDatasetTransfer: state => rendered.push(state), restoreDatasetDownloads: async () => {},
    $: id => fields[id] ||= {textContent: ""}});
  new vm.Script(source.slice(start, end)).runInContext(context);
  return {context, requests, rendered, fields, scheduled};
}

test("an older download response cannot replace a newly selected dataset", async () => {
  const {context, requests, rendered, scheduled} = downloads();
  const old = context.pollDatasetDownload();
  context.datasetTransfer = {id: "newer", status: "downloading"};
  const current = context.pollDatasetDownload();
  requests[1].resolve({id: "newer", status: "downloading"});
  await current;
  requests[0].resolve({id: "older", status: "ready"});
  await old;
  assert.equal(context.datasetTransfer.id, "newer");
  assert.deepEqual(rendered.map(state => state.id), ["newer"]);
  assert.equal(scheduled.length, 1);
});

test("obsolete download failures cannot overwrite current status", async () => {
  const {context, requests, fields} = downloads();
  const old = context.pollDatasetDownload();
  context.datasetTransfer = {id: "newer", status: "downloading"};
  const current = context.pollDatasetDownload();
  requests[1].resolve({id: "newer", status: "ready"});
  await current;
  requests[0].reject(new Error("Old failure"));
  await old;
  assert.equal(fields["dataset-status"], undefined);
});
