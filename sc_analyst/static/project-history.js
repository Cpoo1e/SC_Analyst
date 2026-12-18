"use strict";

const ProjectHistory = (() => {
  const host = document.getElementById("project-history");
  let current = null, key = null, version = 0;

  function describe(filters) {
    const parts = [];
    const limit = (rule, value) => {
      const bound = value === "adaptive" ? "MAD" : value === null ? "Off" : value + (rule === "max_pct_mt" ? "%" : "");
      return `${qcFields[rule] || rule} ${bound}`;
    };
    for (const rule of Object.keys(qcFields)) {
      if (filters.adaptive?.includes(rule)) parts.push(limit(rule, "adaptive"));
      else if (filters.thresholds?.[rule] != null) parts.push(limit(rule, filters.thresholds[rule]));
    }
    const overrides = Object.entries(filters.sample_overrides || {});
    const sampleMad = overrides.some(([, rules]) => Object.values(rules).includes("adaptive"));
    if (filters.adaptive?.length || sampleMad) {
      const scope = filters.adaptive?.length && filters.mad_scope === "pooled" ? "pooled" : "per sample";
      parts.push(`MAD × ${filters.mad_multiplier} (${scope}, ${filters.mad_transform === "log1p" ? "log1p" : "raw"} counts/genes)`);
    }
    const doublets = filters.doublets;
    if (doublets && doublets.mode !== "off") parts.push(`Doublets ${doublets.mode} · ${doublets.batch_key} · expected rate ${doublets.expected_rate} · cutoff ${doublets.threshold ?? "auto"}`);
    for (const [sample, rules] of overrides) {
      for (const [rule, value] of Object.entries(rules)) parts.push(`${sample} · ${limit(rule, value)}${value === "adaptive" ? " within sample" : ""}`);
    }
    return parts.join("  ·  ") || "No filters";
  }

  function render(rows) {
    const numbers = new Map(rows.map((row, index) => [row.id, rows.length - index]));
    const panel = document.createElement("details");
    panel.open = Boolean(host.querySelector("details[open]"));
    const summary = document.createElement("summary");
    summary.textContent = "Project history";
    const label = document.createElement("span");
    label.className = "summary-note";
    label.textContent = `Version ${numbers.get(current.id)} of ${rows.length}`;
    summary.append(label);
    const list = document.createElement("ol");
    list.setAttribute("aria-label", "Saved filter versions, newest first");
    for (const row of rows) {
      const item = document.createElement("li");
      const active = row.id === current.id;
      const link = document.createElement(active ? "div" : "a");
      if (active) link.setAttribute("aria-current", "page");
      else link.href = row.ready ? `/qc/${row.id}#cell-qc` : `/?run=${row.id}`;
      const title = document.createElement("strong");
      title.textContent = `V${numbers.get(row.id)}` + (row.name ? " · " + row.name : "") + (active ? " · Current" : "");
      const retained = document.createElement("span");
      retained.textContent = row.cells_retained == null ? row.status.replaceAll("_", " ") :
        `${row.cells_retained.toLocaleString()} / ${row.cells_before.toLocaleString()} retained`;
      const time = document.createElement("small");
      const parent = numbers.get(row.parent_id);
      time.textContent = new Date(row.created_at).toLocaleString() + (parent ? ` · from V${parent}` : "");
      const rules = document.createElement("span");
      rules.className = "version-rules";
      rules.textContent = describe(row.filters);
      link.append(title, retained, time, rules);
      item.append(link);
      list.append(item);
    }
    const hint = document.createElement("p");
    hint.textContent = "Open a saved version to review it. Applying edits creates a new version and keeps later results.";
    panel.append(summary, hint, list);
    host.replaceChildren(panel);
    host.hidden = false;
  }

  async function update(run, force = false) {
    const next = run && JSON.stringify([run.id, run.name, run.status, run.completed]);
    if (!force && key === next) return;
    const request = ++version;
    if (current?.id !== run?.id) { host.hidden = true; host.replaceChildren(); }
    current = run;
    key = next;
    if (!run) return;
    try {
      const rows = await api(`/api/runs/${run.id}/history`);
      if (request === version) render(rows);
    } catch {
      if (request !== version) return;
      const retry = document.createElement("button");
      retry.type = "button";
      retry.textContent = "Retry loading project history";
      retry.addEventListener("click", () => update(current, true));
      host.replaceChildren(retry);
      host.hidden = false;
    }
  }

  host.addEventListener("click", event => {
    if (event.target.closest("a") && document.getElementById("draft-actions")?.hidden === false &&
        !window.confirm("Discard unapplied filters and open this saved version?")) event.preventDefault();
  });
  for (const event of ["run-removed", "run-renamed"]) document.addEventListener(event, () => update(current, true));
  window.addEventListener("pageshow", event => { if (event.persisted) update(current, true); });
  return {update};
})();
