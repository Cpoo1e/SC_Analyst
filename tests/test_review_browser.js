const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const {spawn} = require("node:child_process");
const {once} = require("node:events");
const test = require("node:test");

test("QC views, linked drafts and responsive layout work in a real browser", {skip: process.env.SC_GUI_BROWSER !== "1", timeout: 60000}, async () => {
  const root = path.resolve(__dirname, "..");
  const output = path.join(root, "results", "gui-review");
  const profile = path.join(output, "browser-" + process.pid);
  fs.mkdirSync(profile, {recursive: true});
  const browser = spawn(process.env.SC_BROWSER_PATH || "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe", ["--headless=new", "--remote-debugging-port=0", "--user-data-dir=" + profile, "--no-first-run", "--no-default-browser-check", "--disable-background-networking", "--disable-component-update", "--disable-sync", "--disable-breakpad", "--disable-crash-reporter", "about:blank"], {stdio: "ignore", windowsHide: true});
  let socket;
  let call;
  try {
    const portFile = path.join(profile, "DevToolsActivePort");
    const deadline = Date.now() + 20000;
    while (!fs.existsSync(portFile) && Date.now() < deadline) await new Promise((resolve) => setTimeout(resolve, 100));
    assert.ok(fs.existsSync(portFile), "The browser debugging endpoint did not start.");
    const port = fs.readFileSync(portFile, "utf8").split(/\r?\n/)[0];
    const targets = await (await fetch(`http://127.0.0.1:${port}/json/list`)).json();
    socket = new WebSocket(targets.find((target) => target.type === "page").webSocketDebuggerUrl);
    await once(socket, "open");
    let nextId = 0;
    const pending = new Map(), errors = [], mutations = [];
    socket.addEventListener("message", (event) => {
      const message = JSON.parse(event.data);
      if (message.id) {
        const job = pending.get(message.id);
        if (job) { clearTimeout(job.timer); pending.delete(message.id); message.error ? job.reject(new Error(message.error.message)) : job.resolve(message.result); }
      }
      if (message.method === "Runtime.exceptionThrown") errors.push(message.params.exceptionDetails.exception?.description || message.params.exceptionDetails.text);
      if (message.method === "Network.requestWillBeSent" && message.params.request.method === "POST" && /\/api\/runs\/[^/]+\/(revise|resume|pause|cancel)$/.test(message.params.request.url)) mutations.push(message.params.request.url);
    });
    call = (method, params = {}) => new Promise((resolve, reject) => {
      const id = ++nextId;
      const timer = setTimeout(() => { pending.delete(id); reject(new Error("Browser command timed out: " + method)); }, 10000);
      pending.set(id, {resolve, reject, timer}); socket.send(JSON.stringify({id, method, params}));
    });
    const evaluate = async (expression) => {
      const result = await call("Runtime.evaluate", {expression, returnByValue: true, awaitPromise: true});
      if (result.exceptionDetails) throw new Error(result.exceptionDetails.exception?.description || result.exceptionDetails.text);
      return result.result.value;
    };
    const waitFor = async (expression) => {
      const until = Date.now() + 10000;
      while (Date.now() < until) { if (await evaluate(expression)) return; await new Promise((resolve) => setTimeout(resolve, 100)); }
      throw new Error("Browser condition timed out: " + expression + "; errors: " + errors.join("; "));
    };
    const capture = async (name) => { const result = await call("Page.captureScreenshot", {format: "png", captureBeyondViewport: false}); fs.writeFileSync(path.join(output, name + ".png"), Buffer.from(result.data, "base64")); };
    await call("Runtime.enable"); await call("Page.enable"); await call("Network.enable");
    await call("Emulation.setDeviceMetricsOverride", {width: 1440, height: 1050, deviceScaleFactor: 1, mobile: false});
    const runs = await (await fetch("http://127.0.0.1:8000/api/runs")).json();
    const run = runs.find((item) => item.completed.includes("preview"));
    assert.ok(run, "A saved QC preview is needed for this read-only browser regression.");
    const saved = await (await fetch(`http://127.0.0.1:8000/api/runs/${run.id}/qc`)).json();
    await call("Page.navigate", {url: `http://127.0.0.1:8000/qc/${run.id}#overview`});
    await waitFor("document.querySelectorAll('#stats strong').length === 3 && document.querySelector('#sample-select').value !== ''");
    await evaluate("if (document.documentElement.dataset.theme === 'dark') document.querySelector('#theme-toggle').click()");
    const sample = await evaluate("document.querySelector('#sample-select').value");
    const counts = await evaluate("[...document.querySelectorAll('#stats strong')].map(item => Number(item.textContent.replace(/[^0-9]/g, '')))");
    assert.deepEqual(counts, [saved.report.samples[sample].before, saved.report.samples[sample].retained, saved.report.samples[sample].before - saved.report.samples[sample].retained]);
    assert.equal(await evaluate("document.querySelectorAll('[role=tabpanel]:not([hidden])').length"), 1);
    await capture("overview-desktop");
    await evaluate("document.querySelector('#theme-toggle').click()");
    assert.equal(await evaluate("document.documentElement.dataset.theme"), "dark");
    await call("Page.reload");
    await waitFor("document.querySelectorAll('#stats strong').length === 3");
    assert.equal(await evaluate("document.documentElement.dataset.theme"), "dark");
    await capture("overview-dark");
    await evaluate("document.querySelector('#tab-cell-qc').click()");
    await evaluate("document.querySelector('#review-settings').click()");
    assert.equal(await evaluate("document.querySelector('#filter-dialog').open"), true);
    await waitFor("document.querySelector('#ws-bound-min_genes') && !document.querySelector('#ws-export').disabled");
    assert.equal(await evaluate("document.querySelectorAll('.linked-charts .interactive-plot').length"), 2);
    assert.equal(await evaluate("document.querySelector('#linked-primary svg > rect').getAttribute('fill') === SCTheme.colors().background"), true);
    await evaluate("for (const id of ['ws-bound-min_genes', 'ws-bound-max_genes']) { document.getElementById(id).value = '0'; document.getElementById(id).dispatchEvent(new Event('change')); }");
    await waitFor("!document.querySelector('#ws-export').disabled && /^0\\s/.test(document.querySelector('#draft-retention strong').textContent)");
    await evaluate("document.querySelector('#close-filters').click(); document.querySelector('#cell-rule-select').value = 'max_genes'; document.querySelector('#cell-rule-select').dispatchEvent(new Event('change'))");
    await waitFor("!document.querySelector('#ws-export').disabled && document.querySelector('#cell-rule-select').value === 'max_genes'");
    assert.match(await evaluate("document.querySelector('#rule-impact').textContent"), /Maximum genes/);
    await capture("cell-qc-desktop");
    await evaluate("document.querySelector('#ws-fullscreen').click()");
    await waitFor("document.fullscreenElement !== null || document.querySelector('#ws-plot-card').classList.contains('workspace-expanded')");
    await evaluate("if (document.fullscreenElement) document.exitFullscreen(); document.dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape'}));");
    await evaluate("document.querySelector('#tab-gene-qc').click()");
    await evaluate("document.querySelector('#gene-suggestions').open = true");
    await waitFor("document.querySelector('#gene-results button') !== null");
    await evaluate("document.querySelector('#gene-results button').click()");
    await waitFor("!document.querySelector('#gene-profile').hidden");
    await capture("gene-qc-desktop");
    await evaluate("document.querySelector('#tab-samples').click()");
    await waitFor("document.querySelector('#sample-comparison table') !== null");
    await evaluate("document.querySelector('#tab-methods').click()");
    assert.equal(await evaluate("document.querySelector('#view-methods').hidden"), false);
    await evaluate("document.querySelector('#tab-overview').click()");
    assert.deepEqual(await evaluate("[...document.querySelectorAll('#stats strong')].map(item => Number(item.textContent.replace(/[^0-9]/g, '')))"), counts);
    await call("Emulation.setDeviceMetricsOverride", {width: 390, height: 844, deviceScaleFactor: 1, mobile: true});
    await evaluate("window.dispatchEvent(new Event('resize'))");
    await new Promise((resolve) => setTimeout(resolve, 300));
    assert.ok(await evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1"), "The mobile overview overflows horizontally.");
    await capture("overview-mobile");
    await evaluate("document.querySelector('#tab-overview').focus(); document.querySelector('#tab-overview').dispatchEvent(new KeyboardEvent('keydown', {key: 'ArrowRight', bubbles: true}));");
    await waitFor("document.querySelector('#view-cell-qc').hidden === false");
    assert.equal(await evaluate("document.activeElement.id"), "tab-cell-qc");
    assert.ok(await evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1"), "The mobile Cell QC view overflows horizontally.");
    await capture("cell-qc-mobile");
    assert.deepEqual(errors, []);
    assert.deepEqual(mutations, []);
    const after = await (await fetch(`http://127.0.0.1:8000/api/runs/${run.id}`)).json();
    assert.deepEqual(after.request, saved.run.request);
  } finally {
    if (call && socket?.readyState === WebSocket.OPEN) await call("Browser.close").catch(() => {});
    socket?.close();
    if (browser.exitCode === null) browser.kill();
  }
});
