"use strict";

const QCConsole = (() => {
  const el = id => document.getElementById(id);
  let runId = null, cursor = 0, version = 0, controller = null, busy = false;

  function timestamp(value) {
    const date = value ? new Date(value) : null;
    return date && Number.isFinite(date.getTime()) ? date.toISOString().replace("T", " ").replace("Z", " UTC") : "Time not recorded";
  }

  function appendEvent(list, event) {
    const row = document.createElement("li"); row.dataset.level = event.level;
    const time = document.createElement("time"); time.textContent = timestamp(event.at); if (event.at) time.setAttribute("datetime", event.at);
    const stage = document.createElement("span"); stage.className = "console-stage"; stage.textContent = `[${event.stage} · ${event.level}]`;
    const message = document.createElement("span"); message.textContent = event.message;
    row.append(time, stage, message); list.append(row);
  }

  function updateCount() {
    const count = el("console-events").children.length, setup = el("console-setup-events");
    el("console-count").textContent = setup ? `${count} run · ${setup.children.length} setup` : `${count} events`;
  }

  function recordSetup(message) {
    appendEvent(el("console-setup-events"), {at: new Date().toISOString(), stage: "setup", level: "info", message});
    updateCount();
    if (el("console-follow").checked) el("console-output").scrollTop = el("console-output").scrollHeight;
  }

  function setOpen(open) {
    el("console-toggle").setAttribute("aria-expanded", String(open));
    el("console-panel").hidden = !open;
    document.body.classList.toggle("console-open", open);
    try { (window.scAnalyst || localStorage).setItem("sc_analyst_console_open", String(open)); } catch (_) {}
    if (open) {
      if (el("console-follow").checked) el("console-output").scrollTop = el("console-output").scrollHeight;
      refresh();
    }
    else { version++; controller?.abort(); busy = false; }
  }

  function selectRun(run) {
    const next = run?.id || null;
    el("console-run").textContent = next ? `Run ${next.slice(0, 8)} · ${run.status.replaceAll("_", " ")}` : "No analysis selected";
    if (next === runId) return;
    version++; controller?.abort(); busy = false; runId = next; cursor = 0;
    el("console-events").replaceChildren(); updateCount();
    el("console-status").textContent = next ? "Open the console to load recorded history." : "Select or start an analysis to view its activity.";
    if (!el("console-panel").hidden) refresh();
  }

  async function refresh() {
    if (!runId || busy || el("console-panel").hidden || document.hidden) return;
    busy = true;
    const ownVersion = version, selected = runId;
    controller = new AbortController();
    try {
      let more = true;
      while (more && ownVersion === version) {
        const response = await fetch(`/api/runs/${selected}/activity?after=${cursor}`, {signal: controller.signal});
        const result = await response.json();
        if (ownVersion !== version) return;
        if (!response.ok) throw new Error(typeof result.detail === "string" ? result.detail : "Activity history is unavailable.");
        const fragment = document.createDocumentFragment();
        for (const event of result.events) appendEvent(fragment, event);
        el("console-events").append(fragment);
        cursor = result.cursor; more = result.has_more;
        updateCount();
        el("console-status").textContent = result.warning || "Recorded operations · UTC timestamps · older runs may contain only stage-level history. Long algorithms report boundaries, not every internal step.";
        if (el("console-follow").checked && result.events.length) el("console-output").scrollTop = el("console-output").scrollHeight;
      }
    } catch (error) {
      if (ownVersion === version && error.name !== "AbortError") el("console-status").textContent = `${error.message} Retrying while the console is open.`;
    } finally { if (ownVersion === version) busy = false; }
  }

  el("console-toggle").addEventListener("click", () => setOpen(el("console-panel").hidden));
  el("console-follow").addEventListener("change", () => { if (el("console-follow").checked) el("console-output").scrollTop = el("console-output").scrollHeight; });
  el("activity-console").addEventListener("keydown", event => {
    if (event.key === "Escape" && !el("console-panel").hidden) { event.preventDefault(); setOpen(false); el("console-toggle").focus(); }
  });
  let saved = false;
  try { saved = (window.scAnalyst || localStorage).getItem("sc_analyst_console_open") === "true"; } catch (_) {}
  setOpen(saved);
  setInterval(refresh, 2500);
  return {selectRun, recordSetup};
})();
