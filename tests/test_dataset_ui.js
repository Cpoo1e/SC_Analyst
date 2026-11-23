const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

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
