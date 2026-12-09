"use strict";

const fs = require("node:fs"), path = require("node:path"), {spawn} = require("node:child_process");
const {once} = require("node:events"), {randomBytes} = require("node:crypto");
const root = path.resolve(__dirname, ".."), output = path.join(root, "results/validation");
const token = randomBytes(32).toString("hex"), profile = path.join(output, "browser-" + Date.now());
const environment = {...process.env, SC_BENCH_TOKEN: token, TEMP: path.join(output, "tmp"), TMP: path.join(output, "tmp"), PYTHONDONTWRITEBYTECODE: "1", OPENBLAS_NUM_THREADS: "1", OMP_NUM_THREADS: "1"};

(async () => {
  let browser, socket, serial = 0;
  const server = spawn(path.join(root, "desktop/build/python/python.exe"), ["-B", path.join(__dirname, "browser_fixture.py")], {cwd: root, env: environment, windowsHide: true});
  let address = "", errors = "";
  server.stdout.on("data", chunk => { address += chunk; });
  server.stderr.on("data", chunk => { errors = (errors + chunk).slice(-12000); });
  const pause = ms => new Promise(resolve => setTimeout(resolve, ms));
  try {
    const deadline = Date.now() + 60000;
    while (!address.includes("\n") && Date.now() < deadline && server.exitCode === null) await pause(100);
    if (!address.includes("\n")) throw new Error("Fixture startup failed: " + errors);
    const {origin, run_id: runId} = JSON.parse(address.split("\n")[0]);
    while (Date.now() < deadline) {
      try { if ((await fetch(origin + "/api/app", {headers: {"X-SC-Desktop-Token": token}})).ok) break; } catch (_) {}
      await pause(100);
    }
    browser = spawn(process.env.SC_BROWSER_PATH || "C:/Program Files/Google/Chrome/Application/chrome.exe", ["--headless=new", "--remote-debugging-port=0", "--user-data-dir=" + profile, "--no-first-run", "--no-default-browser-check", "--disable-background-networking", "--disable-component-update", "--disable-sync", "--disable-breakpad", "about:blank"], {env: environment, windowsHide: true, stdio: "ignore"});
    const portFile = path.join(profile, "DevToolsActivePort");
    while (!fs.existsSync(portFile) && Date.now() < deadline) await pause(100);
    const port = fs.readFileSync(portFile, "utf8").split(/\r?\n/)[0];
    const targets = await (await fetch(`http://127.0.0.1:${port}/json/list`)).json();
    socket = new WebSocket(targets.find(item => item.type === "page").webSocketDebuggerUrl);
    await once(socket, "open");
    const pending = new Map(), requests = new Set(), responses = [], pageErrors = [];
    socket.addEventListener("message", event => {
      const message = JSON.parse(event.data);
      if (message.id) {
        const request = pending.get(message.id);
        if (request) { clearTimeout(request.timer); pending.delete(message.id); message.error ? request.reject(new Error(message.error.message)) : request.resolve(message.result); }
      }
      if (message.method === "Runtime.exceptionThrown") pageErrors.push(message.params.exceptionDetails.text);
      if (message.method === "Network.responseReceived" && message.params.response.url.endsWith("/qc/workspace")) requests.add(message.params.requestId);
      if (message.method === "Network.loadingFinished" && requests.has(message.params.requestId)) responses.push(message.params.encodedDataLength);
    });
    const call = (method, params = {}) => new Promise((resolve, reject) => {
      const id = ++serial, timer = setTimeout(() => { pending.delete(id); reject(new Error(method + " timed out")); }, 30000);
      pending.set(id, {resolve, reject, timer}); socket.send(JSON.stringify({id, method, params}));
    });
    const evaluate = async expression => {
      const value = await call("Runtime.evaluate", {expression, returnByValue: true, awaitPromise: true});
      if (value.exceptionDetails) throw new Error(value.exceptionDetails.text);
      return value.result.value;
    };
    const wait = async expression => {
      const until = Date.now() + 90000;
      while (Date.now() < until) { if (await evaluate(expression)) return; await pause(25); }
      throw new Error("UI did not become ready: " + expression);
    };
    await call("Runtime.enable"); await call("Page.enable"); await call("Network.enable");
    await call("Network.setExtraHTTPHeaders", {headers: {"X-SC-Desktop-Token": token}});
    await call("Emulation.setDeviceMetricsOverride", {width: 1440, height: 1050, deviceScaleFactor: 1, mobile: false});
    const started = performance.now();
    await call("Page.navigate", {url: `${origin}/qc/${runId}#cell-qc`});
    await wait("document.querySelector('#ws-export') && !document.querySelector('#ws-export').disabled && document.querySelector('#ws-status').textContent === ''");
    const initialSeconds = (performance.now() - started) / 1000;
    const changes = [];
    for (const [id, value] of [["ws-color", "sample"], ["ws-display", "points"], ["ws-display", "density"]]) {
      const count = responses.length, start = performance.now();
      await evaluate(`document.getElementById('${id}').value='${value}'; document.getElementById('${id}').dispatchEvent(new Event('change'))`);
      while (responses.length <= count) { if (performance.now() - start > 90000) throw new Error("Plot request timed out"); await pause(25); }
      await wait("!document.querySelector('#ws-export').disabled && document.querySelector('#ws-status').textContent === ''");
      await evaluate("new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))");
      changes.push({control: id, value, seconds: (performance.now() - start) / 1000, response_bytes: responses.at(-1)});
    }
    if (pageErrors.length) throw new Error(pageErrors.join("\n"));
    const peak = await (await fetch(origin + "/bench-memory", {headers: {"X-SC-Desktop-Token": token}})).json();
    const screenshot = await call("Page.captureScreenshot", {format: "png"});
    fs.writeFileSync(path.join(output, "browser-100k.png"), Buffer.from(screenshot.data, "base64"));
    fs.writeFileSync(path.join(output, "browser.json"), JSON.stringify({fixture: "replicated PBMC3K, 100000 cells", initial_seconds: initialSeconds, changes, server_peak: peak, page_errors: pageErrors, browser: await call("Browser.getVersion")}, null, 2));
    await call("Browser.close");
  } finally {
    socket?.close();
    if (browser?.exitCode === null) browser.kill();
    if (server.exitCode === null) server.kill();
  }
})().catch(error => { process.stderr.write(error.stack + "\n"); process.exitCode = 1; });
