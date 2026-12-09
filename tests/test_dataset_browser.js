const assert = require("node:assert/strict");
const fs = require("node:fs");
const http = require("node:http");
const path = require("node:path");
const {spawn} = require("node:child_process");
const {once} = require("node:events");
const test = require("node:test");

test("public dataset search, download, matrix selection and cancellation work in Chrome", {timeout: 60000}, async () => {
  const root = path.resolve(__dirname, "..");
  const output = path.join(root, "results", "dataset-tests");
  const profile = path.join(output, "browser-" + process.pid);
  fs.mkdirSync(profile, {recursive: true});
  const file = {id: "f".repeat(24), name: "<study>_raw.tar.gz", size: 1024, kind: "Archive — contents checked after download", selectable: true};
  const study = {source: "NCBI GEO", accession: "GSE123", title: "<script> must remain plain text", organism: "Homo sapiens", url: "https://www.ncbi.nlm.nih.gov/geo/query/acc.cgi?acc=GSE123", description: "Test description", files: [file], related: ["GSM456"], warnings: []};
  const catalog = {id: "a".repeat(32), accession: "GSE123", studies: [study], checked: [{source: "NCBI GEO", accession: "GSE123", status: "Found"}]};
  const makeState = id => ({id, accession: "GSE123", status: "downloading", files: [{...file, downloaded_bytes: 512}], current_file: file.name, created_at: new Date().toISOString(), error: null, warnings: [], source: catalog, candidates: [], metadata: []});
  let state = null, polls = 0, mutations = [], lookups = [];
  const server = http.createServer(async (request, response) => {
    const url = new URL(request.url, "http://localhost");
    response.setHeader("Content-Security-Policy", "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'");
    if (url.pathname.startsWith("/api/")) {
      response.setHeader("Content-Type", "application/json");
      if (request.method === "POST") mutations.push(url.pathname);
      if (url.pathname === "/api/runs") { response.end("[]"); return; }
      if (url.pathname === "/api/datasets/lookup") {
        lookups.push(url.searchParams.get("accession"));
        if (url.searchParams.get("accession") === "BAD") { response.statusCode = 400; response.end(JSON.stringify({detail: "Enter a supported accession."})); return; }
        response.end(JSON.stringify(catalog)); return;
      }
      if (url.pathname === "/api/datasets/downloads" && request.method === "GET") { response.end(JSON.stringify(state ? [state] : [])); return; }
      if (url.pathname === "/api/datasets/downloads" && request.method === "POST") {
        let body = "";
        for await (const chunk of request) body += chunk;
        assert.deepEqual(JSON.parse(body), {catalog_id: catalog.id, file_ids: [file.id]});
        state = makeState(state ? "c".repeat(32) : "b".repeat(32)); polls = 0;
        response.statusCode = 201; response.end(JSON.stringify(state)); return;
      }
      if (url.pathname.endsWith("/cancel")) { state.status = "cancelled"; state.error = "Download cancelled. No QC run was started."; response.end(JSON.stringify(state)); return; }
      if (url.pathname.startsWith("/api/datasets/downloads/")) {
        if (++polls >= 2 && state.id.startsWith("b")) {
          state.status = "ready"; state.files[0].downloaded_bytes = 1024; state.current_file = null;
          state.candidates = [{path: `public/${state.id}/matrices/1`, name: "PBMC", format: "10x MTX", note: "Exact matching triplet."}, {path: `public/${state.id}/matrices/2`, name: "PBMC_2", format: "10x MTX", note: "Second sample."}];
          state.metadata = [{path: `public/${state.id}/files/metadata.csv`, name: "metadata.csv"}];
        }
        response.end(JSON.stringify(state)); return;
      }
      response.statusCode = 404; response.end("{}"); return;
    }
    const filename = url.pathname === "/" ? path.join(root, "sc_analyst", "static", "index.html") : path.join(root, "sc_analyst", url.pathname);
    if (!filename.startsWith(path.join(root, "sc_analyst", "static") + path.sep) || !fs.existsSync(filename)) { response.statusCode = 404; response.end(); return; }
    response.setHeader("Content-Type", filename.endsWith(".js") ? "text/javascript" : filename.endsWith(".css") ? "text/css" : "text/html");
    response.end(fs.readFileSync(filename));
  });
  server.listen(0, "127.0.0.1");
  await once(server, "listening");
  const base = `http://127.0.0.1:${server.address().port}`;
  const browser = spawn(process.env.SC_BROWSER_PATH || "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe", ["--headless=new", "--remote-debugging-port=0", "--user-data-dir=" + profile, "--no-first-run", "--no-default-browser-check", "--disable-background-networking", "--disable-component-update", "--disable-sync", "--disable-breakpad", "--disable-crash-reporter", "about:blank"], {stdio: "ignore", windowsHide: true});
  let socket, call;
  try {
    const portFile = path.join(profile, "DevToolsActivePort");
    const deadline = Date.now() + 20000;
    while (!fs.existsSync(portFile) && Date.now() < deadline) await new Promise(resolve => setTimeout(resolve, 100));
    assert.ok(fs.existsSync(portFile), "Chrome did not start.");
    const port = fs.readFileSync(portFile, "utf8").split(/\r?\n/)[0];
    const targets = await (await fetch(`http://127.0.0.1:${port}/json/list`)).json();
    socket = new WebSocket(targets.find(target => target.type === "page").webSocketDebuggerUrl);
    await once(socket, "open");
    let nextId = 0;
    const pending = new Map(), errors = [];
    socket.addEventListener("message", event => {
      const message = JSON.parse(event.data);
      if (message.id) { const job = pending.get(message.id); if (job) { clearTimeout(job.timer); pending.delete(message.id); message.error ? job.reject(new Error(message.error.message)) : job.resolve(message.result); } }
      if (message.method === "Runtime.exceptionThrown") errors.push(message.params.exceptionDetails.exception?.description || message.params.exceptionDetails.text);
    });
    call = (method, params = {}) => new Promise((resolve, reject) => {
      const id = ++nextId;
      const timer = setTimeout(() => { pending.delete(id); reject(new Error("Browser command timed out: " + method)); }, 10000);
      pending.set(id, {resolve, reject, timer}); socket.send(JSON.stringify({id, method, params}));
    });
    const evaluate = async expression => { const result = await call("Runtime.evaluate", {expression, returnByValue: true, awaitPromise: true}); if (result.exceptionDetails) throw new Error(result.exceptionDetails.exception?.description || result.exceptionDetails.text); return result.result.value; };
    const waitFor = async expression => { const until = Date.now() + 12000; while (Date.now() < until) { if (await evaluate(expression)) return; await new Promise(resolve => setTimeout(resolve, 100)); } throw new Error("Condition timed out: " + expression + "; " + errors.join("; ")); };
    const capture = async name => { const image = await call("Page.captureScreenshot", {format: "png"}); fs.writeFileSync(path.join(output, name + ".png"), Buffer.from(image.data, "base64")); };
    await call("Runtime.enable"); await call("Page.enable");
    await call("Emulation.setDeviceMetricsOverride", {width: 1440, height: 1050, deviceScaleFactor: 1, mobile: false});
    await call("Page.navigate", {url: base});
    await waitFor("document.querySelector('#dataset-search') && document.querySelector('#thresholds select')");
    assert.equal(await evaluate("document.querySelector('#public-datasets').hidden"), true);
    assert.deepEqual(lookups, []);
    assert.equal(await evaluate("document.querySelector('#run-button').hidden"), true);
    assert.equal(await evaluate("document.querySelector('#setup-options').hidden"), true);
    await capture("setup-empty-light");
    await evaluate("document.querySelector('#setup-next').click()");
    assert.equal(await evaluate("document.querySelector('#setup-data').hidden"), false);
    assert.match(await evaluate("document.querySelector('#message').textContent"), /Choose a count matrix/);
    await evaluate("document.querySelector('#source-public').click(); document.querySelector('#dataset-accession').value = 'GSE123'; document.querySelector('#dataset-search').click()");
    await waitFor("document.querySelector('#dataset-results input[type=checkbox]') !== null");
    assert.equal(await evaluate("document.querySelector('#dataset-results h3').textContent"), study.title);
    assert.equal(await evaluate("document.querySelectorAll('#dataset-results script').length"), 0);
    assert.equal(await evaluate("document.querySelector('#dataset-download').disabled"), true);
    await evaluate("document.querySelector('#dataset-results input[type=checkbox]').click(); document.querySelector('#dataset-download').click()");
    await waitFor("document.querySelector('#dataset-matrices') !== null");
    assert.equal(await evaluate("document.querySelector('#input-path').value"), "");
    assert.equal(await evaluate("document.querySelector('#dataset-matrix')"), null);
    assert.equal(await evaluate("document.querySelector('.dataset-multiple')"), null);
    await evaluate("document.querySelector('#dataset-matrices input').click(); document.querySelector('#dataset-add-samples').click(); document.querySelector('#metadata-path').value = document.querySelector('#dataset-metadata-options option').value; document.querySelector('#metadata-path').dispatchEvent(new Event('input'))");
    assert.equal(await evaluate("document.querySelector('#input-path').value"), `public/${"b".repeat(32)}/matrices/1`);
    assert.match(await evaluate("document.querySelector('#metadata-path').value"), /metadata.csv$/);
    assert.equal(await evaluate("document.querySelector('#context-species').value"), "Homo sapiens");
    assert.ok(await evaluate("document.querySelector('#dataset-saved') !== null"));
    await evaluate("document.querySelector('#dataset-edit-selection').click(); document.querySelector('#dataset-matrix-all').click(); document.querySelector('#dataset-add-samples').click()");
    assert.equal(await evaluate("document.querySelector('#input-mode')"), null);
    assert.deepEqual(await evaluate("requestFromForm().inputs.map(input => input.sample_id)"), ["PBMC", "PBMC_2"]);
    assert.equal(await evaluate("requestFromForm().input_path"), "");
    assert.equal(await evaluate("requestFromForm().metadata_path"), null);
    assert.equal(await evaluate("requestFromForm().doublets.batch_key"), "capture");
    assert.match(await evaluate("requestFromForm().inputs[0].metadata_path"), /metadata.csv$/);
    assert.equal(await evaluate("document.querySelectorAll('#sample-editor').length"), 1);
    assert.equal(await evaluate("document.querySelector('#sample-exceptions').open"), false);
    await capture("setup-data-loaded-light");
    await evaluate("document.querySelector('#setup-next').click()");
    assert.equal(await evaluate("document.querySelector('#setup-options').hidden"), false);
    assert.equal(await evaluate("document.querySelector('#shared-qc-filters').open"), false);
    assert.equal(await evaluate("document.querySelector('#shared-qc-filters').nextElementSibling.id"), "sample-exceptions");
    await capture("setup-options-light");
    await evaluate("document.querySelector('#sample-exceptions > summary').click(); document.querySelector('#sample-exception-rule').value='max_pct_mt'; document.querySelector('#sample-exception-rule').dispatchEvent(new Event('change')); document.querySelector('#sample-exception-value').value='18'; document.querySelector('#sample-exception-value').dispatchEvent(new Event('input'))");
    assert.deepEqual(await evaluate("requestFromForm().sample_overrides"), {});
    assert.equal(await evaluate("document.querySelector('#sample-exception-value').form.id"), "sample-exception-draft");
    await evaluate("document.querySelector('#add-sample-exception').click(); document.querySelector('#sample-edit-select').selectedIndex=1; document.querySelector('#sample-edit-select').dispatchEvent(new Event('change')); document.querySelector('#sample-exception-rule').value='max_counts'; document.querySelector('#sample-exception-rule').dispatchEvent(new Event('change')); document.querySelector('#sample-exception-mode').value='adaptive'; document.querySelector('#sample-exception-mode').dispatchEvent(new Event('change')); document.querySelector('#add-sample-exception').click()");
    assert.equal(await evaluate("document.querySelector('#sample-exceptions').open"), true);
    assert.equal(await evaluate("document.querySelector('#sample-metadata-options').open"), false);
    assert.equal(await evaluate("document.querySelector('#exception-review').open"), false);
    assert.equal(await evaluate("document.querySelectorAll('#qc-option-exceptions li').length"), 2);
    await evaluate("document.querySelector('#qc-option-exceptions button.text-button').click()");
    assert.equal(await evaluate("document.querySelector('#sample-exception-rule').value"), "max_pct_mt");
    assert.equal(await evaluate("document.querySelector('#sample-exception-value').value"), "18");
    await evaluate("document.querySelector('#setup-next').click()");
    assert.equal(await evaluate("document.querySelector('#setup-review').hidden"), false);
    assert.match(await evaluate("document.querySelector('#review-input').textContent"), /2 selected sample matrices/);
    assert.match(await evaluate("document.querySelector('#review-rules').textContent"), /All Off/);
    assert.match(await evaluate("document.querySelector('#review-next').textContent"), /pause/);
    await evaluate("document.querySelector('#exception-review > summary').click()");
    assert.equal(await evaluate("document.querySelectorAll('#all-sample-exceptions li').length"), 2);
    assert.match(await evaluate("document.querySelector('#all-sample-exceptions').textContent"), /PBMC.*18%.*PBMC_2.*MAD within this sample/s);
    assert.equal(await evaluate("document.querySelector('#run-button').hidden"), false);
    assert.equal(await evaluate("document.querySelectorAll('#console-setup-events li').length"), 2);
    assert.match(await evaluate("document.querySelector('#console-setup-events').textContent"), /UTC.*Added exception for PBMC/s);
    assert.deepEqual(await evaluate("requestFromForm().sample_overrides"), {PBMC: {max_pct_mt: 18}, PBMC_2: {max_counts: "adaptive"}});
    await evaluate("document.querySelector('#exception-review').scrollIntoView({block:'center',behavior:'instant'})");
    await capture("exceptions-review-light");
    await evaluate("document.querySelector('#all-sample-exceptions button.icon-button').click()");
    assert.deepEqual(await evaluate("requestFromForm().sample_overrides"), {PBMC_2: {max_counts: "adaptive"}});
    assert.match(await evaluate("document.querySelector('#console-setup-events li:last-child').textContent"), /Removed exception for PBMC/);
    await evaluate("document.querySelector('#setup-back').click(); document.querySelector('#sample-edit-select').selectedIndex=0; document.querySelector('#sample-edit-select').dispatchEvent(new Event('change')); document.querySelector('#add-sample-exception').click(); document.querySelector('#setup-step-0').click()");
    await evaluate("document.querySelectorAll('#sample-input-list input')[1].click()");
    assert.deepEqual(await evaluate("requestFromForm().inputs.map(input=>input.sample_id)"), ["PBMC"]);
    assert.deepEqual(await evaluate("requestFromForm().sample_overrides"), {PBMC: {max_pct_mt: 18}});
    assert.match(await evaluate("document.querySelector('#all-sample-exceptions').textContent"), /PBMC_2.*Not selected/s);
    await evaluate("document.querySelectorAll('#sample-input-list input')[1].click()");
    assert.deepEqual(await evaluate("requestFromForm().sample_overrides.PBMC_2"), {max_counts: "adaptive"});
    await evaluate("document.querySelector('#setup-step-1').click(); document.querySelector('#shared-qc-filters').open=true; document.querySelector('#min_counts-mode').value='value'; document.querySelector('#min_counts-mode').dispatchEvent(new Event('change')); document.querySelector('#setup-next').click()");
    assert.equal(await evaluate("document.querySelector('#setup-options').hidden"), false);
    assert.equal(await evaluate("document.querySelector('#shared-qc-filters').open"), true);
    await evaluate("document.querySelector('#min_counts').value='5'; document.querySelector('#setup-next').click()");
    assert.match(await evaluate("document.querySelector('#review-rules').textContent"), /Minimum counts.*5/);
    await capture("setup-review-light");
    await evaluate("document.querySelector('#setup-step-0').click()");
    await evaluate("document.querySelector('#sample-input-search').focus()");
    await call("Input.dispatchKeyEvent", {type: "rawKeyDown", key: "Enter", code: "Enter", windowsVirtualKeyCode: 13});
    await call("Input.dispatchKeyEvent", {type: "keyUp", key: "Enter", code: "Enter", windowsVirtualKeyCode: 13});
    await evaluate("window.scrollTo({top: 0, behavior: 'instant'})");
    await capture("dataset-ready-light");
    await evaluate("document.querySelector('#theme-toggle').click()");
    await capture("dataset-ready-dark");
    await evaluate("document.querySelector('#exception-review').scrollIntoView({block:'center',behavior:'instant'})");
    await capture("exceptions-review-dark");
    await call("Emulation.setDeviceMetricsOverride", {width: 390, height: 844, deviceScaleFactor: 1, mobile: true});
    await evaluate("document.querySelector('#setup-step-2').click()");
    await evaluate("document.querySelector('#exception-review').scrollIntoView({block:'center',behavior:'instant'})");
    assert.ok(await evaluate("document.documentElement.scrollWidth <= innerWidth + 1"));
    await capture("exceptions-review-mobile");
    await evaluate("document.querySelector('#console-toggle').click()");
    assert.equal(await evaluate("document.querySelector('#console-panel').hidden"), false);
    assert.ok(await evaluate("document.querySelector('#console-setup-events li:last-child').getBoundingClientRect().width <= innerWidth"));
    await capture("exceptions-console-mobile");
    await evaluate("document.querySelector('#console-toggle').click()");
    await capture("dataset-ready-mobile");
    await evaluate("document.querySelector('#setup-step-0').click()");
    await evaluate("[...document.querySelectorAll('#dataset-downloads button')].find(button=>button.textContent==='Review repository files').click(); document.querySelector('#dataset-download').click()");
    await waitFor("[...document.querySelectorAll('#dataset-downloads button')].some(b => b.textContent === 'Cancel download')");
    await evaluate("[...document.querySelectorAll('#dataset-downloads button')].find(b => b.textContent === 'Cancel download').click()");
    await waitFor("document.querySelector('#dataset-downloads').textContent.includes('cancelled')");
    await evaluate("document.querySelector('#dataset-accession').value = 'BAD'; document.querySelector('#dataset-accession').dispatchEvent(new KeyboardEvent('keydown', {key: 'Enter', bubbles: true, cancelable: true}))");
    await waitFor("document.querySelector('#dataset-status').textContent === 'Enter a supported accession.'");
    assert.equal(await evaluate("document.querySelector('#dataset-download')"), null);
    assert.deepEqual(lookups, ["GSE123", "BAD"]);
    assert.equal(mutations.filter(route => route.startsWith("/api/runs")).length, 0);
    assert.deepEqual(errors, []);
  } finally {
    if (call && socket?.readyState === WebSocket.OPEN) await call("Browser.close").catch(() => {});
    socket?.close();
    if (browser.exitCode === null) browser.kill();
    server.closeAllConnections();
    await new Promise(resolve => server.close(resolve));
  }
});
