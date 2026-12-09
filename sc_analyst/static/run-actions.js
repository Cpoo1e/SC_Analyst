"use strict";

const RunActions = (() => {
  const el = id => document.getElementById(id);
  let selected = null, opener = null, busy = false;
  const active = run => ["running", "pause_requested", "cancelling"].includes(run.status);
  const label = run => run.name || inputLabel(run.request) + (run.parent_id ? " · revision" : "");

  function setBusy(value) {
    busy = value;
    for (const dialog of [el("run-options"), el("run-removal")]) for (const button of dialog.querySelectorAll("button")) button.disabled = value;
    el("open-run-removal").disabled = value || active(selected);
  }

  function close(dialog) {
    if (busy) return;
    dialog.close();
    if (opener?.isConnected) opener.focus();
  }

  function open(run, trigger) {
    if (busy) return;
    selected = run; opener = trigger;
    el("run-name").value = label(run);
    el("run-options-error").textContent = "";
    const last = run.completed?.at(-1);
    el("run-save-status").textContent = `Run ${run.id.slice(0, 8)} · ` + (last ? `Latest completed checkpoint: ${last}. Stages are saved automatically.` : "Analysis settings are saved. No scientific stage has completed yet.");
    el("run-removal-note").textContent = active(run) ? "Pause or stop this run before removing it." : "Removing a run permanently deletes its stored results.";
    setBusy(false);
    el("run-options").showModal();
    el("run-name").focus(); el("run-name").select();
  }

  for (const id of ["run-options", "run-removal"]) el(id).addEventListener("cancel", event => { if (busy) event.preventDefault(); });
  el("close-run-options").addEventListener("click", () => close(el("run-options")));
  el("cancel-run-removal").addEventListener("click", () => close(el("run-removal")));
  el("rename-run").addEventListener("submit", async event => {
    event.preventDefault();
    if (busy || !selected) return;
    if (!el("run-name").value.trim()) { el("run-options-error").textContent = "Enter an analysis name."; return; }
    setBusy(true); el("run-options-error").textContent = "";
    try {
      const renamed = await api(`/api/runs/${selected.id}/rename`, {name: el("run-name").value.trim()});
      selected = renamed;
      el("run-options").close();
      document.dispatchEvent(new CustomEvent("run-renamed", {detail: {id: renamed.id, name: renamed.name}}));
    } catch (error) { el("run-options-error").textContent = error.message; }
    finally { setBusy(false); }
  });
  el("open-run-removal").addEventListener("click", () => {
    if (busy || !selected || active(selected)) return;
    el("remove-run-name").textContent = label(selected) + ` · Run ${selected.id.slice(0, 8)}`;
    el("run-removal-error").textContent = "";
    el("run-options").close(); el("run-removal").showModal();
    el("cancel-run-removal").focus();
  });
  el("confirm-run-removal").addEventListener("click", async () => {
    if (busy || !selected) return;
    const id = selected.id;
    setBusy(true); el("run-removal-error").textContent = "";
    try {
      const result = await api(`/api/runs/${id}/remove`, {run_id: id, confirmed: true});
      el("run-removal").close();
      if (location.pathname === `/qc/${id}` || new URLSearchParams(location.search).get("run") === id) {
        location.assign(result.cleanup_pending ? "/?cleanup_pending=1" : "/");
      } else document.dispatchEvent(new CustomEvent("run-removed", {detail: {id, cleanup_pending: result.cleanup_pending}}));
    } catch (error) { el("run-removal-error").textContent = error.message; }
    finally { setBusy(false); }
  });
  el("manage-current-run")?.addEventListener("click", async event => {
    const button = event.currentTarget;
    button.disabled = true;
    try { open(await api(`/api/runs/${location.pathname.split("/").at(-1)}`), button); }
    catch (error) { document.dispatchEvent(new CustomEvent("run-actions-error", {detail: error.message})); }
    finally { button.disabled = false; }
  });
  return {open, label};
})();
