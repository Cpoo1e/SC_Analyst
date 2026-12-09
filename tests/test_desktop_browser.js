const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const {spawn} = require("node:child_process");
const {once} = require("node:events");
const test = require("node:test");

const root = path.resolve(__dirname, "..");
const executable = path.join(root, "desktop/dist/win-unpacked/SC_Analyst.exe");

test("packaged Windows app runs QC privately and preserves history after reopening", {timeout: 240000, skip: process.platform !== "win32" || !fs.existsSync(executable)}, async () => {
  const output = path.join(root, "results/desktop-browser", String(Date.now()));
  const profile = path.join(output, "user-data-研究");
  fs.mkdirSync(profile, {recursive: true});
  const matrix = path.join(output, "counts.csv");
  fs.writeFileSync(matrix, "cell_id,MT-A,GENE1,GENE2,GENE3\n" + Array.from({length: 12}, (_, index) => `${String(index + 1).padStart(3, "0")},${index ? index + 1 : 0},${index ? 2 : 0},${index ? 3 : 0},1`).join("\n") + "\n");
  let child, socket, call, origin, runId;
  const errors = [];

  async function launch() {
    let diagnostics = "";
    const environment = {...process.env, SC_ANALYST_USER_DATA: profile, TEMP: output, TMP: output, PATH: path.join(process.env.SystemRoot, "System32")};
    delete environment.ELECTRON_RUN_AS_NODE; delete environment.NODE_OPTIONS;
    child = spawn(executable, ["--remote-debugging-port=0", "--no-first-run"], {windowsHide: true, env: environment, stdio: ["ignore", "ignore", "pipe"]});
    child.stderr.on("data", chunk => { diagnostics = (diagnostics + chunk.toString()).slice(-12000); });
    const until = Date.now() + 90000;
    let endpoint;
    while (Date.now() < until) {
      if (child.exitCode !== null) throw new Error("Desktop stopped: " + diagnostics);
      const match = diagnostics.match(/DevTools listening on (ws:\/\/[^\s]+)/);
      if (match) {
        const port = new URL(match[1]).port;
        const targets = await (await fetch(`http://127.0.0.1:${port}/json/list`)).json();
        endpoint = targets.find(target => target.type === "page")?.webSocketDebuggerUrl;
        if (endpoint) break;
      }
      await new Promise(resolve => setTimeout(resolve, 100));
    }
    assert.ok(endpoint, "Desktop debugging endpoint did not start: " + diagnostics);
    socket = new WebSocket(endpoint);
    await once(socket, "open");
    let serial = 0;
    const pending = new Map();
    socket.addEventListener("message", event => {
      const message = JSON.parse(event.data);
      if (message.id) {
        const request = pending.get(message.id);
        if (request) { clearTimeout(request.timer); pending.delete(message.id); message.error ? request.reject(new Error(message.error.message)) : request.resolve(message.result); }
      }
      if (message.method === "Runtime.exceptionThrown") errors.push(message.params.exceptionDetails.exception?.description || message.params.exceptionDetails.text);
    });
    call = (method, params = {}) => new Promise((resolve, reject) => {
      const id = ++serial, timer = setTimeout(() => { pending.delete(id); reject(new Error("Desktop command timed out: " + method)); }, 15000);
      pending.set(id, {resolve, reject, timer}); socket.send(JSON.stringify({id, method, params}));
    });
    await call("Runtime.enable"); await call("Page.enable");
  }

  async function evaluate(expression) {
    const result = await call("Runtime.evaluate", {expression, returnByValue: true, awaitPromise: true});
    if (result.exceptionDetails) throw new Error(result.exceptionDetails.exception?.description || result.exceptionDetails.text);
    return result.result.value;
  }

  async function waitFor(expression) {
    const until = Date.now() + 90000;
    while (Date.now() < until) {
      if (await evaluate(`(() => { try { return (${expression}); } catch { return false; } })()`)) return;
      await new Promise(resolve => setTimeout(resolve, 150));
    }
    throw new Error("Desktop condition timed out: " + expression + "; " + await evaluate("document.body.innerText"));
  }

  async function close() {
    const exited = once(child, "exit");
    await evaluate("window.close()");
    let timer;
    try {
      await Promise.race([exited, new Promise((_, reject) => { timer = setTimeout(() => reject(new Error("Desktop did not shut down cleanly.")), 15000); })]);
    } finally { clearTimeout(timer); }
    socket.close(); socket = null;
  }

  try {
    await launch();
    await waitFor("document.querySelector('[data-app-version]')?.textContent.includes('0.2.0') && document.querySelector('#min_counts-mode')");
    origin = await evaluate("location.origin");
    assert.equal((await fetch(origin + "/api/runs")).status, 401);
    assert.equal(await evaluate("typeof window.require"), "undefined");
    assert.deepEqual(await evaluate("Object.keys(window.scAnalyst)"), ["chooseInput", "getItem", "setItem"]);
    assert.equal(await evaluate("window.scAnalyst.getItem('arbitrary-file')"), null);
    await evaluate("if (document.documentElement.dataset.theme !== 'dark') document.querySelector('#theme-toggle').click()");
    assert.match(await evaluate("document.querySelector('#input-location-hint').textContent"), /on your computer/);
    assert.deepEqual(await evaluate("api('/api/datasets/downloads')"), []);
    await evaluate(`document.querySelector('#input-path').value = ${JSON.stringify(matrix)}; document.querySelector('#input-path').dispatchEvent(new Event('input')); document.querySelector('#setup-next').click(); document.querySelector('#shared-qc-filters').open=true; document.querySelector('#min_counts-mode').value='value'; document.querySelector('#min_counts-mode').dispatchEvent(new Event('change')); document.querySelector('#min_counts').value='5'; document.querySelector('#pause-metrics').checked=true; document.querySelector('#pause-preview').checked=false; document.querySelector('#setup-next').click()`);
    assert.match(await evaluate("document.querySelector('#review-rules').textContent"), /Minimum counts.*5/);
    assert.equal(await evaluate("document.querySelector('#workspace').hidden"), true);
    const reviewImage = await call("Page.captureScreenshot", {format: "png"});
    fs.writeFileSync(path.join(output, "setup-review-dark.png"), Buffer.from(reviewImage.data, "base64"));
    await evaluate("document.querySelector('#run-button').click()");
    await waitFor("currentRun?.status === 'paused' && currentRun.completed.includes('metrics')");
    runId = await evaluate("currentRun.id");
    assert.equal(await evaluate("currentRun.completed.includes('plan')"), false);
    assert.equal(await evaluate("document.querySelector('#report-entry').hidden"), true);
    assert.equal(await evaluate("document.querySelector('#history .history-item').getAttribute('href')"), `/?run=${runId}`);
    await call("Page.navigate", {url: origin + "/qc/" + runId});
    await waitFor("location.pathname === '/' && currentRun?.status === 'paused'");
    assert.equal(await evaluate("document.querySelector('#report-entry').hidden"), true);
    assert.equal(await evaluate("document.querySelector('#resume').textContent"), "Build QC rules");
    await evaluate("document.querySelector('#resume').click()");
    await waitFor("currentRun?.status === 'completed' || currentRun?.status === 'failed'");
    assert.equal(await evaluate("currentRun.status"), "completed", await evaluate("JSON.stringify(currentRun)"));
    assert.equal(await evaluate("document.querySelector('#setup-card').hidden"), true);
    assert.equal(await evaluate("document.querySelector('#report-entry').hidden"), false);
    runId = await evaluate("currentRun.id");
    await call("Page.navigate", {url: origin + "/qc/" + runId});
    await waitFor("document.querySelectorAll('#stats strong').length === 3");
    assert.deepEqual(await evaluate("[...document.querySelectorAll('#stats strong')].map(node=>node.textContent)"), ["12", "11", "1"]);
    const provenance = await evaluate(`fetch('/api/runs/${runId}/artifacts/export/provenance.json').then(response=>response.json())`);
    assert.equal(provenance.inputs.n_cells, 12);
    assert.equal(provenance.retention.cells_retained, 11);
    await evaluate("document.querySelector('#tab-cell-qc').click()");
    await waitFor("document.querySelector('#ws-status').textContent === ''");
    await evaluate("document.querySelector('#manage-current-run').click()");
    await waitFor("document.querySelector('#run-options').open");
    await evaluate("document.querySelector('#run-name').value='QC renamed'; document.querySelector('#rename-run button[type=submit]').click()");
    await waitFor("!document.querySelector('#run-options').open && document.querySelector('#dataset-name').textContent === 'QC renamed'");
    assert.equal(await evaluate("document.querySelector('#sidebar-project-name').textContent"), "QC renamed");
    const image = await call("Page.captureScreenshot", {format: "png"});
    fs.writeFileSync(path.join(output, "desktop-cell-qc.png"), Buffer.from(image.data, "base64"));
    await close();
    await assert.rejects(fetch(origin + "/api/app"));
    await launch();
    await waitFor(`document.querySelector('#history')?.textContent.includes('QC renamed')`);
    assert.equal(await evaluate("document.documentElement.dataset.theme"), "dark", await evaluate("JSON.stringify({theme: document.documentElement.dataset.theme, saved: window.scAnalyst.getItem('sc_analyst_theme')})"));
    assert.equal(await evaluate(`api('/api/runs').then(runs=>runs.find(run=>run.id===${JSON.stringify(runId)})?.status)`), "completed");
    await evaluate("document.querySelector('#history .history-actions').click()");
    await waitFor("document.querySelector('#run-options').open");
    const optionsImage = await call("Page.captureScreenshot", {format: "png"});
    fs.writeFileSync(path.join(output, "history-options.png"), Buffer.from(optionsImage.data, "base64"));
    await evaluate("document.querySelector('#run-name').value='Donor A <img src=x>'; document.querySelector('#rename-run button[type=submit]').click()");
    await waitFor("!document.querySelector('#run-options').open && document.querySelector('#history').textContent.includes('Donor A <img src=x>')");
    assert.equal(await evaluate("document.querySelectorAll('#history img').length"), 0);
    await close();
    await launch();
    await waitFor("document.querySelector('#history')?.textContent.includes('Donor A <img src=x>')");
    await evaluate("document.querySelector('#history .history-actions').click(); document.querySelector('#open-run-removal').click()");
    await waitFor("document.querySelector('#run-removal').open");
    const removalImage = await call("Page.captureScreenshot", {format: "png"});
    fs.writeFileSync(path.join(output, "history-removal.png"), Buffer.from(removalImage.data, "base64"));
    assert.equal(await evaluate("document.activeElement.id"), "cancel-run-removal");
    await evaluate("document.querySelector('#cancel-run-removal').click()");
    assert.equal(await evaluate(`api('/api/runs').then(runs=>runs.some(run=>run.id===${JSON.stringify(runId)}))`), true);
    await evaluate("document.querySelector('#history .history-actions').click(); document.querySelector('#open-run-removal').click(); document.querySelector('#confirm-run-removal').click()");
    await waitFor("!document.querySelector('#run-removal').open && !document.querySelector('#history .history-item')");
    assert.equal(fs.existsSync(path.join(profile, "runs", runId)), false);
    assert.equal(fs.existsSync(matrix), true);
    await close();
    assert.deepEqual(errors, []);
  } finally {
    socket?.close();
    if (child?.exitCode === null) child.kill();
  }
});
