"use strict";

const RunActions = (() => {
  const el = id => document.getElementById(id);
  let selected = null, opener = null, busy = false;
  const active = run => run.active || ["running", "pause_requested", "cancelling"].includes(run.status);
  const resource = () => `/api/${selected.latest_id ? "projects" : "runs"}/${selected.id}`;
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
    const project = Boolean(run.latest_id);
    const kind = project ? "project" : "version";
    const title = project ? "Project" : "Version";
    el("run-options-title").textContent = title + " options";
    el("rename-run").querySelector("label").textContent = title + " name";
    el("open-run-removal").textContent = "Remove " + kind + "…";
    el("run-removal-title").textContent = "Permanently remove this " + kind + "?";
    el("cancel-run-removal").textContent = "Keep " + kind;
    el("remove-run-name").nextElementSibling.textContent = project
      ? "This deletes the saved counts, all branches, results and activity history. External source files are kept. This cannot be undone."
      : "This deletes this version and its results. Other versions and external source files are kept. This cannot be undone.";
    el("run-save-status").textContent = project ? `${run.source} · ${run.version_count} saved ${run.version_count === 1 ? "version" : "versions"}`
      : (last ? `Last checkpoint · ${last}. Stages are saved automatically.` : "Settings saved. No stage has completed yet.");
    el("run-removal-note").textContent = active(run) ? "Pause or stop the analysis before removal."
      : project ? "Removes all versions in this project." : "Only this version will be removed.";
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
      const renamed = await api(resource() + "/rename", {name: el("run-name").value.trim()});
      selected = renamed;
      el("run-options").close();
      document.dispatchEvent(new CustomEvent(renamed.latest_id ? "project-renamed" : "run-renamed", {detail: {id: renamed.id, name: renamed.name}}));
    } catch (error) { el("run-options-error").textContent = error.message; }
    finally { setBusy(false); }
  });
  el("open-run-removal").addEventListener("click", () => {
    if (busy || !selected || active(selected)) return;
    el("remove-run-name").textContent = label(selected) + (selected.latest_id
      ? ` · ${selected.version_count} saved ${selected.version_count === 1 ? "version" : "versions"} · ${selected.id.slice(0, 8)}` : ` · ${selected.id.slice(0, 8)}`);
    el("run-removal-error").textContent = "";
    el("run-options").close(); el("run-removal").showModal();
    el("cancel-run-removal").focus();
  });
  el("confirm-run-removal").addEventListener("click", async () => {
    if (busy || !selected) return;
    const id = selected.id;
    setBusy(true); el("run-removal-error").textContent = "";
    try {
      const confirmation = selected.latest_id
        ? {project_id: id, latest_id: selected.latest_id, version_count: selected.version_count}
        : {run_id: id};
      const result = await api(resource() + "/remove", {...confirmation, confirmed: true});
      el("run-removal").close();
      if (selected.latest_id || location.pathname === `/qc/${id}` || new URLSearchParams(location.search).get("run") === id) {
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
