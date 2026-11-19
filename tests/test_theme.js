const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

function theme({saved = null, darkSystem = false, blockedStorage = false} = {}) {
  const callbacks = {}, writes = [], notifications = [];
  const root = {dataset: {}};
  const button = {attributes: {}, setAttribute(name, value) { this.attributes[name] = value; }, addEventListener(name, callback) { callbacks[name] = callback; }};
  const system = {matches: darkSystem, addEventListener(name, callback) { callbacks.system = callback; }};
  const context = vm.createContext({Event: class {constructor(type) { this.type = type; }},
    document: {documentElement: root, getElementById: () => button, dispatchEvent(event) { notifications.push(event.type); }, addEventListener(name, callback) { callbacks[name] = callback; }},
    window: {matchMedia: () => system, addEventListener(name, callback) { callbacks[name] = callback; }},
    localStorage: {getItem() { if (blockedStorage) throw new Error("Unavailable"); return saved; }, setItem(key, value) { if (blockedStorage) throw new Error("Unavailable"); writes.push({key, value}); }},
    getComputedStyle: () => ({getPropertyValue: (name) => ({"--surface": " #192126 ", "--text": " #e5edf1 ", "--plot-grid": " #2b3942 "})[name] || ""})});
  const source = fs.readFileSync(path.join(__dirname, "..", "sc_analyst", "static", "theme.js"), "utf8");
  new vm.Script(source).runInContext(context);
  callbacks.DOMContentLoaded();
  return {root, button, callbacks, writes, notifications, system, api: vm.runInContext("SCTheme", context)};
}

test("the initial theme follows the system until a preference is saved", () => {
  const app = theme({darkSystem: true});
  assert.equal(app.root.dataset.theme, "dark");
  assert.equal(app.button.attributes["aria-pressed"], "true");
  app.system.matches = false;
  app.callbacks.system();
  assert.equal(app.root.dataset.theme, "light");
});

test("a saved preference wins and toggling persists an accessible state", () => {
  const app = theme({saved: "light", darkSystem: true});
  assert.equal(app.root.dataset.theme, "light");
  app.callbacks.click();
  assert.equal(app.root.dataset.theme, "dark");
  assert.equal(app.button.attributes["aria-label"], "Dark mode");
  assert.equal(app.button.attributes["aria-pressed"], "true");
  assert.deepEqual(app.writes, [{key: "sc_analyst_theme", value: "dark"}]);
  app.system.matches = false;
  app.callbacks.system();
  assert.equal(app.root.dataset.theme, "dark");
});

test("theme changes notify plots and use shared CSS colour tokens", () => {
  const app = theme();
  app.callbacks.click();
  assert.equal(app.notifications.at(-1), "sc-theme-change");
  assert.equal(app.api.colors().background, "#192126");
  assert.equal(app.api.colors().text, "#e5edf1");
  assert.equal(app.api.colors().grid, "#2b3942");
});

test("storage failures do not prevent theme switching", () => {
  const app = theme({blockedStorage: true});
  app.callbacks.click();
  assert.equal(app.root.dataset.theme, "dark");
});

test("preference changes in another tab update the current theme", () => {
  const app = theme();
  app.callbacks.storage({key: "sc_analyst_theme", newValue: "dark"});
  assert.equal(app.root.dataset.theme, "dark");
  app.callbacks.storage({key: "sc_analyst_theme", newValue: null});
  assert.equal(app.root.dataset.theme, "light");
});
