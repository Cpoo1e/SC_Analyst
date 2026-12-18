"use strict";

const {app, BrowserWindow, dialog, ipcMain, Menu, session, shell} = require("electron");
const {spawn, execFile} = require("node:child_process");
const {randomBytes} = require("node:crypto");
const fs = require("node:fs");
const path = require("node:path");
const {pathToFileURL} = require("node:url");

if (process.env.SC_ANALYST_USER_DATA) app.setPath("userData", path.resolve(process.env.SC_ANALYST_USER_DATA));
const userData = app.getPath("userData");
fs.mkdirSync(userData, {recursive: true});
app.setPath("sessionData", path.join(userData, "browser"));
app.setPath("crashDumps", path.join(userData, "cache", "crashes"));
app.setAppLogsPath(path.join(userData, "logs"));
app.commandLine.appendSwitch("disable-background-networking");
app.commandLine.appendSwitch("disable-component-update");
app.commandLine.appendSwitch("disable-logging");

let window, backend, origin = "", quitting = false, closing = false;
const token = randomBytes(32).toString("hex");
const loadingURL = pathToFileURL(path.join(__dirname, "loading.html")).href;
const preferencesPath = path.join(userData, "preferences.json");
let preferences = {};
try {
  const saved = JSON.parse(fs.readFileSync(preferencesPath, "utf8"));
  if (saved && typeof saved === "object" && !Array.isArray(saved)) preferences = saved;
} catch (_) {}

function isInternal(url) {
  try { return Boolean(origin) && new URL(url).origin === origin; } catch (_) { return false; }
}

async function backendRequest(endpoint) {
  const response = await fetch(origin + endpoint, {headers: {"X-SC-Desktop-Token": token}, signal: AbortSignal.timeout(4000)});
  if (!response.ok) throw new Error("The local analysis service is unavailable.");
  return response.json();
}

function startBackend() {
  const runtime = path.join(app.isPackaged ? process.resourcesPath : path.join(__dirname, "build"), "python");
  const executable = path.join(runtime, process.platform === "win32" ? "python.exe" : "bin/python3");
  if (!fs.existsSync(executable)) throw new Error("The bundled analysis engine is missing. Reinstall SC_Analyst from the complete desktop package.");
  const environment = {...process.env, PYTHONDONTWRITEBYTECODE: "1", PYTHONNOUSERSITE: "1", PYTHONSAFEPATH: "1"};
  for (const name of Object.keys(environment)) {
    if (name.startsWith("SC_") || ["PYTHONPATH", "PYTHONHOME"].includes(name)) delete environment[name];
  }
  backend = spawn(executable, ["-m", "sc_analyst.desktop"], {cwd: runtime, env: environment, windowsHide: true, stdio: ["pipe", "pipe", "pipe"]});
  backend.stdin.on("error", () => {});
  backend.stdin.write(JSON.stringify({data_directory: userData, token}) + "\n");
  return new Promise((resolve, reject) => {
    let output = "", errors = "", ready = false;
    const timer = setTimeout(() => reject(new Error("The analysis engine did not start within two minutes. Close the app and try again.")), 120000);
    backend.stderr.on("data", chunk => { errors = (errors + chunk.toString()).slice(-6000); });
    backend.stdout.on("data", chunk => {
      if (ready) return;
      output += chunk.toString();
      if (!output.includes("\n")) return;
      try {
        const address = JSON.parse(output.split("\n")[0]).origin;
        if (!/^http:\/\/127\.0\.0\.1:\d+$/.test(address)) throw new Error("Invalid local engine address.");
        origin = address; ready = true; clearTimeout(timer); resolve();
      } catch (error) { clearTimeout(timer); reject(error); }
    });
    backend.once("error", error => { clearTimeout(timer); reject(error); });
    backend.once("exit", () => {
      clearTimeout(timer);
      if (!ready) reject(new Error(errors || "The analysis engine stopped during startup."));
      else if (!quitting) {
        dialog.showErrorBox("SC_Analyst engine stopped", "Your saved checkpoints are preserved. Restart the application to continue.\n\n" + errors);
        requestQuit();
      }
    });
  });
}

async function requestQuit() {
  if (closing || quitting) return;
  closing = true;
  try {
    if (origin && backend?.exitCode === null) {
      const [runs, downloads] = await Promise.all([backendRequest("/api/runs?summary=true"), backendRequest("/api/datasets/downloads")]);
      if (runs.some(run => ["running", "pause_requested", "cancelling"].includes(run.status)) || downloads.some(job => ["queued", "downloading", "preparing"].includes(job.status))) {
        const answer = await dialog.showMessageBox(window, {type: "question", title: "Close SC_Analyst?", message: "Analysis or downloading is still running.", detail: "Closing stops the current operation. Completed analysis checkpoints are kept; an unfinished stage runs again when you resume. Incomplete downloads must be started again.", buttons: ["Keep working", "Stop and close"], defaultId: 0, cancelId: 0});
        if (answer.response === 0) return;
      }
    }
  } catch (_) {
    const answer = await dialog.showMessageBox(window, {type: "warning", message: "The analysis engine is not responding.", detail: "Close the application? Saved checkpoints will remain available.", buttons: ["Keep open", "Close"], defaultId: 0, cancelId: 0});
    if (answer.response === 0) return;
  } finally { closing = false; }
  quitting = true;
  if (backend && backend.exitCode === null) {
    await new Promise(resolve => {
      const timer = setTimeout(() => {
        if (process.platform === "win32") execFile(path.join(process.env.SystemRoot, "System32", "taskkill.exe"), ["/PID", String(backend.pid), "/T", "/F"], {windowsHide: true}, () => { backend.kill(); resolve(); });
        else { backend.kill(); resolve(); }
      }, 10000);
      backend.once("exit", () => { clearTimeout(timer); resolve(); });
      backend.stdin.end();
    });
  }
  app.quit();
}

async function chooseInput(event, kind) {
  if (event.senderFrame !== window.webContents.mainFrame || !isInternal(event.senderFrame.url) || !["counts", "metadata"].includes(kind)) throw new Error("Invalid file selection request.");
  let folder = false;
  if (kind === "counts") {
    const answer = await dialog.showMessageBox(window, {type: "question", title: "Open count data", message: "What would you like to open?", buttons: ["Count matrix file", "10x matrix folder", "Cancel"], defaultId: 0, cancelId: 2});
    if (answer.response === 2) return null;
    folder = answer.response === 1;
  }
  const filters = kind === "metadata" ? [{name: "Cell metadata", extensions: ["csv", "tsv"]}] : [{name: "Count matrices", extensions: ["h5", "hdf5", "h5ad", "csv", "tsv"]}];
  const result = await dialog.showOpenDialog(window, {title: folder ? "Select the folder containing matrix, barcodes and features" : "Select " + (kind === "metadata" ? "cell metadata" : "a count matrix"), properties: [folder ? "openDirectory" : "openFile"], filters: folder ? [] : [...filters, {name: "All files", extensions: ["*"]}]});
  return result.canceled ? null : result.filePaths[0];
}

function preference(event, key, value) {
  if (event.sender.id !== window.webContents.id || event.senderFrame?.parent !== null || !isInternal(event.senderFrame.url) || typeof key !== "string") { event.returnValue = null; return; }
  if (!["sc_analyst_theme", "sc_analyst_sidebar", "sc_analyst_console_open"].includes(key) && !/^sc_analyst_genes_[a-f0-9]{32}$/.test(key)) { event.returnValue = null; return; }
  if (value === undefined) { event.returnValue = preferences[key] ?? null; return; }
  if (typeof value !== "string" || value.length > 65536) { event.returnValue = null; return; }
  preferences[key] = value;
  try {
    fs.writeFileSync(preferencesPath + ".tmp", JSON.stringify(preferences), {mode: 0o600});
    fs.renameSync(preferencesPath + ".tmp", preferencesPath);
    event.returnValue = null;
  } catch (_) { event.returnValue = false; }
}

async function openApplication() {
  window = new BrowserWindow({width: 1380, height: 920, minWidth: 900, minHeight: 640, title: `SC_Analyst ${app.getVersion()}`, backgroundColor: "#f6f7f9", webPreferences: {preload: path.join(__dirname, "preload.cjs"), nodeIntegration: false, contextIsolation: true, sandbox: true, webSecurity: true, spellcheck: false, backgroundThrottling: false}});
  window.on("close", event => { if (!quitting) { event.preventDefault(); requestQuit(); } });
  window.webContents.on("page-title-updated", event => { event.preventDefault(); window.setTitle(`SC_Analyst ${app.getVersion()}`); });
  window.webContents.on("will-navigate", (event, url) => {
    if (isInternal(url)) return;
    event.preventDefault();
    if (url.startsWith("https://")) shell.openExternal(url);
  });
  window.webContents.on("will-redirect", (event, url) => { if (!isInternal(url)) event.preventDefault(); });
  window.webContents.setWindowOpenHandler(({url}) => {
    if (isInternal(url)) window.loadURL(url);
    else if (url.startsWith("https://")) shell.openExternal(url);
    return {action: "deny"};
  });
  session.defaultSession.setPermissionRequestHandler((_, __, callback) => callback(false));
  session.defaultSession.setPermissionCheckHandler(() => false);
  session.defaultSession.webRequest.onBeforeRequest((details, callback) => {
    const allowed = isInternal(details.url) || details.url === loadingURL || details.url === pathToFileURL(path.join(__dirname, "loading.css")).href || details.url.startsWith("data:");
    callback({cancel: !allowed});
  });
  session.defaultSession.webRequest.onBeforeSendHeaders((details, callback) => {
    if (isInternal(details.url)) details.requestHeaders["X-SC-Desktop-Token"] = token;
    callback({requestHeaders: details.requestHeaders});
  });
  session.defaultSession.on("will-download", (_, item) => item.setSaveDialogOptions({title: "Export SC_Analyst result", defaultPath: path.join(app.getPath("downloads"), path.basename(item.getFilename()))}));
  ipcMain.handle("choose-input", chooseInput);
  ipcMain.on("preference", preference);
  Menu.setApplicationMenu(Menu.buildFromTemplate([
    ...(process.platform === "darwin" ? [{role: "appMenu"}] : []),
    {label: "File", submenu: [{label: "New analysis", accelerator: "CmdOrCtrl+N", click: () => { if (origin) window.loadURL(origin); }}, {type: "separator"}, {label: "Exit", accelerator: process.platform === "darwin" ? "Cmd+Q" : "Alt+F4", click: requestQuit}]},
    {label: "Edit", submenu: [{role: "undo"}, {role: "redo"}, {type: "separator"}, {role: "cut"}, {role: "copy"}, {role: "paste"}, {role: "selectAll"}]},
    {label: "View", submenu: [{role: "reload"}, {type: "separator"}, {role: "resetZoom"}, {role: "zoomIn"}, {role: "zoomOut"}, {role: "togglefullscreen"}]},
    {label: "Help", submenu: [{label: "About SC_Analyst", click: () => dialog.showMessageBox(window, {type: "info", title: "About SC_Analyst", message: `SC_Analyst ${app.getVersion()}`, detail: "Single-cell RNA sequencing quality control.\nAnalysis runs on your computer.\n\nProjects and history:\n" + userData})}]},
  ]));
  await window.loadFile(path.join(__dirname, "loading.html"));
  await startBackend();
  const info = await backendRequest("/api/app");
  if (info.version !== app.getVersion()) throw new Error("The interface and analysis engine versions differ. Reinstall the full application.");
  await window.loadURL(origin);
}

if (!app.requestSingleInstanceLock()) app.quit();
else {
  app.on("second-instance", () => { if (window) { if (window.isMinimized()) window.restore(); window.focus(); } });
  app.on("before-quit", event => { if (!quitting) { event.preventDefault(); requestQuit(); } });
  app.whenReady().then(openApplication).catch(async error => {
    dialog.showErrorBox("SC_Analyst could not start", error.message);
    quitting = true;
    backend?.stdin.end();
    backend?.kill();
    app.quit();
  });
}
