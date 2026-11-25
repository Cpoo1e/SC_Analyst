const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

function consoleView(setup = true) {
  const fields = {}, requests = [], storage = new Map();
  function element(fragment = false) {
    return {fragment, children: [], dataset: {}, attributes: {}, hidden: true, checked: true, textContent: "", scrollTop: 0, scrollHeight: 100,
      addEventListener(name, listener) { this[name] = listener; }, setAttribute(name, value) { this.attributes[name] = value; },
      append(...nodes) { for (const node of nodes) this.children.push(...(node.fragment ? node.children : [node])); }, replaceChildren() { this.children = []; }, focus() {}};
  }
  const context = vm.createContext({Date, Number, AbortController,
    document: {hidden: false, body: {classList: {toggle() {}}}, getElementById: id => !setup && id === "console-setup-events" ? null : fields[id] ||= element(), createElement: () => element(), createDocumentFragment: () => element(true)},
    localStorage: {getItem: key => storage.get(key), setItem: (key, value) => storage.set(key, value)}, setInterval() {},
    fetch: (url, options) => new Promise(resolve => requests.push({url, options, resolve}))});
  const filename = path.join(__dirname, "..", "sc_analyst", "static", "console.js");
  new vm.Script(fs.readFileSync(filename, "utf8"), {filename}).runInContext(context);
  return {console: vm.runInContext("QCConsole", context), fields, requests, storage};
}

test("closed console is read only and requests no activity", () => {
  const {console, fields, requests} = consoleView();
  console.selectRun({id: "a".repeat(32), status: "paused"});
  assert.equal(fields["console-panel"].hidden, true);
  assert.equal(requests.length, 0);
});

test("opening a setup-only console follows the newest entry only when requested", () => {
  const {console, fields} = consoleView();
  console.recordSetup("Added exception");
  fields["console-output"].scrollTop = 0;
  fields["console-toggle"].click();
  assert.equal(fields["console-output"].scrollTop, 100);
  fields["console-toggle"].click();
  fields["console-follow"].checked = false;
  fields["console-output"].scrollTop = 10;
  fields["console-toggle"].click();
  assert.equal(fields["console-output"].scrollTop, 10);
});

test("QC results page still shows activity without a setup-events panel", async () => {
  const {console, fields, requests} = consoleView(false);
  console.selectRun({id: "a".repeat(32), status: "paused"});
  fields["console-toggle"].click();
  requests[0].resolve({ok: true, json: async () => ({events: [{id: 1, at: null, stage: "qc", level: "info", message: "Saved metrics"}], cursor: 1, has_more: false})});
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(fields["console-count"].textContent, "1 events");
  assert.equal(fields["console-events"].children[0].children[2].textContent, "Saved metrics");
});

test("console renders UTC timestamps and untrusted messages as text", async () => {
  const {console, fields, requests} = consoleView();
  console.selectRun({id: "a".repeat(32), status: "running"});
  fields["console-toggle"].click();
  requests[0].resolve({ok: true, json: async () => ({events: [{id: 1, at: "2026-11-23T12:34:56+00:00", stage: "import", level: "info", message: "<script>unsafe</script>"}], cursor: 1, has_more: false})});
  await new Promise(resolve => setImmediate(resolve));
  const row = fields["console-events"].children[0];
  assert.match(row.children[0].textContent, /12:34:56.*UTC$/);
  assert.equal(row.children[2].textContent, "<script>unsafe</script>");
  assert.equal(row.children[2].innerHTML, undefined);
  assert.equal(fields["console-output"].scrollTop, 100);
  assert.equal(requests[0].options.method, undefined);
});

test("switching runs rejects an older response and resets its cursor", async () => {
  const {console, fields, requests} = consoleView();
  console.selectRun({id: "a".repeat(32), status: "running"});
  fields["console-toggle"].click();
  console.selectRun({id: "b".repeat(32), status: "paused"});
  assert.equal(requests[0].options.signal.aborted, true);
  requests[0].resolve({ok: true, json: async () => ({events: [{id: 1, message: "Old run"}], cursor: 1, has_more: false})});
  requests[1].resolve({ok: true, json: async () => ({events: [{id: 1, at: null, stage: "run", level: "info", message: "New run"}], cursor: 1, has_more: false})});
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(fields["console-events"].children.length, 1);
  assert.equal(fields["console-events"].children[0].children[2].textContent, "New run");
  assert.equal(fields["console-events"].children[0].children[0].textContent, "Time not recorded");
  assert.match(requests[1].url, /bbbb.*after=0$/);
  fields["console-toggle"].click();
  assert.equal(fields["console-toggle"].attributes["aria-expanded"], "false");
});

test("setup changes are timestamped without a run and survive switching runs without becoming saved activity", async () => {
  const {console, fields, requests} = consoleView();
  console.recordSetup("Added exception for <sample> — mitochondrial: ≤ 18%.");
  assert.equal(requests.length, 0);
  const row = fields["console-setup-events"].children[0];
  assert.match(row.children[0].textContent, /UTC$/);
  assert.equal(row.children[2].textContent, "Added exception for <sample> — mitochondrial: ≤ 18%.");
  assert.equal(row.children[2].innerHTML, undefined);
  console.selectRun({id: "a".repeat(32), status: "running"});
  fields["console-toggle"].click();
  requests[0].resolve({ok: true, json: async () => ({events: [{id: 1, at: null, stage: "run", level: "info", message: "Imported counts"}], cursor: 1, has_more: false})});
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(fields["console-count"].textContent, "1 run · 1 setup");
  console.selectRun(null);
  assert.equal(fields["console-events"].children.length, 0);
  assert.equal(fields["console-setup-events"].children.length, 1);
  assert.equal(fields["console-count"].textContent, "0 run · 1 setup");
});
