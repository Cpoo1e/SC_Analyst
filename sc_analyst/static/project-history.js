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

  const title = row => `V${row.version}` + (row.name ? " · " + row.name : "");

  function element(tag, text, className) {
    const node = document.createElement(tag);
    if (text != null) node.textContent = text;
    if (className) node.className = className;
    return node;
  }

  function compare(selected, records) {
    const box = element("details", null, "version-comparison");
    const choice = element("select");
    choice.id = "compare-version";
    choice.setAttribute("aria-label", "Compare current version with");
    for (const row of records.values()) {
      if (row !== selected) choice.add(new Option(title(row), row.id));
    }
    const previous = host.querySelector("#compare-version")?.value;
    const baseline = previous || selected.parent_id;
    if (records.has(baseline) && baseline !== selected.id) choice.value = baseline;
    const result = element("div");
    result.setAttribute("aria-live", "polite");
    function show() {
      const other = records.get(choice.value);
      const change = [];
      const table = element("table");
      const head = table.createTHead().insertRow();
      for (const name of ["Comparison", title(other), title(selected) + " · Current"]) head.append(element("th", name));
      const body = table.createTBody();
      for (const kind of ["cells", "genes"]) {
        const line = body.insertRow();
        line.append(element("th", "Retained " + kind));
        const key = kind + "_retained";
        for (const row of [other, selected]) {
          line.insertCell().textContent = row[key] == null ? "Pending" : row[key].toLocaleString() + " / " + row[kind + "_before"].toLocaleString();
        }
        if (other[key] != null && selected[key] != null) {
          const delta = selected[key] - other[key];
          change.push(delta.toLocaleString(undefined, {signDisplay: "exceptZero"}) + " " + kind);
        }
      }
      const settings = body.insertRow();
      settings.append(element("th", "QC settings"));
      for (const row of [other, selected]) settings.insertCell().textContent = describe(row.filters) + " · MT prefix " + (row.filters.mt_prefix ?? "—");
      result.replaceChildren(table, element("p", change.length ? "Current minus " + title(other) + " · " + change.join(" · ") : "Retention comparison available after filtering."));
    }
    choice.addEventListener("change", show);
    box.append(element("summary", "Compare versions"), choice, result);
    box.open = Boolean(host.querySelector(".version-comparison[open]"));
    show();
    return box;
  }

  function render(rows) {
    const records = new Map(rows.map(row => [row.id, row]));
    const selected = records.get(current.id);
    const ancestors = new Set();
    let parent = records.get(selected.parent_id);
    while (parent && !ancestors.has(parent.id)) {
      ancestors.add(parent.id);
      parent = records.get(parent.parent_id);
    }
    const panel = element("details");
    panel.open = Boolean(host.querySelector("details[open]"));
    const summary = element("summary", "Project history");
    summary.append(element("span", `${selected.project_name} · V${selected.version} · ${rows.length} saved`, "summary-note"));
    const tools = element("div", null, "version-tools");
    const manage = element("button", "Version options", "text-button");
    manage.type = "button";
    manage.addEventListener("click", () => RunActions.open(current, manage));
    tools.append(element("p", "Open any version and apply filters to branch from it. Drafts stay unsaved."), manage);
    const tree = element("ol", null, "version-tree");
    tree.setAttribute("aria-label", "Saved versions by branch");
    const children = new Map();
    for (const row of rows.slice().reverse()) {
      const key = records.has(row.parent_id) ? row.parent_id : null;
      if (!children.has(key)) children.set(key, []);
      children.get(key).push(row);
    }
    const pending = [{id: null, list: tree}];
    while (pending.length) {
      const {id, list} = pending.pop();
      for (const row of children.get(id)) {
        const active = row === selected;
        const ancestor = ancestors.has(row.id);
        const item = element("li", null, active ? "selected" : ancestor ? "ancestor" : "alternative");
        item.dataset.version = row.version;
        const link = element(active ? "div" : "a");
        if (active) link.setAttribute("aria-current", "page");
        else link.href = row.ready ? `/qc/${row.id}#cell-qc` : `/?run=${row.id}`;
        const badge = active ? " · Current" : ancestor ? " · Ancestor" : ancestors.has(id) || children.get(id).length > 1 ? " · Other branch" : "";
        const retained = row.cells_retained == null ? row.status.replaceAll("_", " ") :
          `${row.cells_retained.toLocaleString()} / ${row.cells_before.toLocaleString()} retained`;
        const origin = id ? " · from V" + records.get(id).version : row.parent_id ? " · Parent removed" : " · Original import";
        link.append(element("strong", title(row) + badge), element("span", retained),
          element("small", new Date(row.created_at).toLocaleString() + origin),
          element("span", describe(row.filters), "version-rules"));
        item.append(link);
        list.append(item);
        const branches = children.get(row.id);
        if (!branches) continue;
        const next = element("ol", null, branches.length > 1 ? "fork" : "");
        item.append(next);
        pending.push({id: row.id, list: next});
      }
    }
    panel.append(summary, tools, tree);
    if (rows.length > 1) panel.append(compare(selected, records));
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
  for (const event of ["run-removed", "run-renamed", "project-renamed"]) document.addEventListener(event, () => update(current, true));
  window.addEventListener("pageshow", event => { if (event.persisted) update(current, true); });
  return {update};
})();
