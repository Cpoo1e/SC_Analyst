const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

function desktop() {
  const calls = [], frame = {url: "http://127.0.0.1:8123/", parent: null};
  const dialog = {showMessageBox: async () => ({response: 0}), showOpenDialog: async (_, options) => { calls.push(options); return {canceled: false, filePaths: ["D:\\counts.csv"]}; }};
  const electron = {app: {setPath() {}, getPath: () => "user-data", setAppLogsPath() {}, commandLine: {appendSwitch() {}}, requestSingleInstanceLock: () => false, quit() {}}, dialog};
  const context = vm.createContext({require: name => name === "electron" ? electron : name === "node:fs" ? {mkdirSync() {}, writeFileSync() {}, renameSync() {}} : require(name), process: {env: {}}, __dirname: path.resolve(__dirname, "../desktop"), URL, fetch: async () => {}, AbortSignal, setTimeout, clearTimeout, frame});
  new vm.Script(fs.readFileSync(path.join(__dirname, "../desktop/main.cjs"), "utf8")).runInContext(context);
  vm.runInContext("origin = 'http://127.0.0.1:8123'; window = {webContents: {id: 1, mainFrame: frame}}", context);
  return {context, frame, dialog, calls};
}

test("desktop navigation accepts only the exact private backend origin", () => {
  const {context} = desktop();
  assert.equal(context.isInternal("http://127.0.0.1:8123/qc/123"), true);
  for (const url of ["http://127.0.0.1:8124/", "http://127.0.0.1:8123.evil.example/", "https://unrelated.example/", "file:///private.txt", "javascript:alert(1)"]) assert.equal(context.isInternal(url), false);
});

test("preference IPC replies exactly once with the saved value and rejects other frames", () => {
  const {context, frame} = desktop();
  const replies = [];
  const event = {sender: {id: 1}, senderFrame: frame, set returnValue(value) { replies.push(value); }};
  context.preference(event, "sc_analyst_theme", "dark");
  assert.deepEqual(replies.splice(0), [null]);
  context.preference(event, "sc_analyst_theme");
  assert.deepEqual(replies.splice(0), ["dark"]);
  context.preference({...event, sender: {id: 2}, set returnValue(value) { replies.push(value); }}, "sc_analyst_theme");
  assert.deepEqual(replies.splice(0), [null]);
  context.preference(event, "arbitrary-file");
  assert.deepEqual(replies.splice(0), [null]);
});

test("native input picker refuses subframes, external pages and arbitrary commands", async () => {
  const {context, frame} = desktop();
  await assert.rejects(context.chooseInput({senderFrame: {url: frame.url}}, "counts"), /Invalid file selection/);
  await assert.rejects(context.chooseInput({senderFrame: frame}, "execute"), /Invalid file selection/);
  frame.url = "https://unrelated.example";
  await assert.rejects(context.chooseInput({senderFrame: frame}, "counts"), /Invalid file selection/);
});

test("native picker distinguishes 10x folders, matrix files and cancellation", async () => {
  const {context, frame, dialog, calls} = desktop();
  assert.equal(await context.chooseInput({senderFrame: frame}, "metadata"), "D:\\counts.csv");
  assert.deepEqual(Array.from(calls[0].properties), ["openFile"]);
  dialog.showMessageBox = async () => ({response: 1});
  await context.chooseInput({senderFrame: frame}, "counts");
  assert.deepEqual(Array.from(calls[1].properties), ["openDirectory"]);
  dialog.showMessageBox = async () => ({response: 0});
  await context.chooseInput({senderFrame: frame}, "counts");
  assert.deepEqual(Array.from(calls[2].filters[0].extensions), ["h5", "hdf5", "h5ad", "csv", "tsv"]);
  dialog.showMessageBox = async () => ({response: 2});
  assert.equal(await context.chooseInput({senderFrame: frame}, "counts"), null);
  assert.equal(calls.length, 3);
});

test("desktop installer and Python backend carry the same visible version", () => {
  const manifest = JSON.parse(fs.readFileSync(path.join(__dirname, "../desktop/package.json"), "utf8"));
  const python = fs.readFileSync(path.join(__dirname, "../sc_analyst/__init__.py"), "utf8").match(/__version__ = "([^"]+)"/)[1];
  assert.equal(manifest.version, python);
  for (const page of ["index.html", "qc.html"]) {
    const html = fs.readFileSync(path.join(__dirname, "../sc_analyst/static", page), "utf8");
    assert.match(html, /data-app-version/);
    assert.match(html, /\/static\/version\.js/);
  }
});
