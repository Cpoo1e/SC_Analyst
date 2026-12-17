"use strict";

const QCPlots = (() => {
  const pad = {left: 72, right: 24, top: 22, bottom: 62};
  const colors = ["#c6d0d8", "#559896", "#c18b3f"];
  const escape = (value) => String(value ?? "").replace(/[&<>"\x27]/g, (character) => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"})[character]);
  const number = (value) => Number(value).toLocaleString(undefined, {maximumSignificantDigits: 5});
  let nextId = 0;
  const mounted = new Set();
  const views = new WeakMap();
  let resizeTimer = null;
  if (typeof document !== "undefined") document.addEventListener("sc-theme-change", () => {
    for (const plot of mounted) if (plot.card.isConnected) plot.schedule();
  });
  if (typeof window !== "undefined") window.addEventListener("resize", () => {
    clearTimeout(resizeTimer);
    resizeTimer = setTimeout(() => {
      for (const plot of mounted) {
        if (plot.card.isConnected) plot.schedule();
        else mounted.delete(plot);
      }
    }, 100);
  });

  function clampView(view, domain) {
    const result = {};
    for (const axis of ["x", "y"]) {
      const low = domain[axis][0], high = domain[axis][1], span = high - low;
      const size = Math.min(span, Math.max(span / 10000, view[axis][1] - view[axis][0]));
      const start = Math.max(low, Math.min(high - size, view[axis][0]));
      result[axis] = [start, start + size];
    }
    return result;
  }

  function commonThresholds(samples) {
    const bounds = Object.values(samples);
    return Object.fromEntries(Object.keys(bounds[0] || {}).map(rule => [rule, bounds.every(sample => sample[rule] === bounds[0][rule]) ? bounds[0][rule] : null]));
  }

  function zoomView(view, domain, factor, anchor = {x: .5, y: .5}) {
    const next = {};
    for (const axis of ["x", "y"]) {
      const span = view[axis][1] - view[axis][0], size = span / factor;
      const start = view[axis][0] + (span - size) * Math.max(0, Math.min(1, anchor[axis]));
      next[axis] = [start, start + size];
    }
    return clampView(next, domain);
  }

  function panView(view, domain, dx, dy) {
    return clampView({x: view.x.map((value) => value + dx), y: view.y.map((value) => value + dy)}, domain);
  }

  function ticks(low, high) {
    const raw = (high - low) / 5, power = 10 ** Math.floor(Math.log10(raw));
    const ratio = raw / power, step = (ratio >= 5 ? 5 : ratio >= 2 ? 2 : 1) * power;
    const values = [];
    for (let value = Math.ceil(low / step) * step; value <= high + step * 1e-8 && values.length < 12; value += step) values.push(Math.abs(value) < step * 1e-8 ? 0 : value);
    return values;
  }

  function color(value) {
    const palette = [[68, 1, 84], [59, 82, 139], [33, 145, 140], [94, 201, 98], [253, 231, 37]];
    const position = Math.max(0, Math.min(1, value)) * (palette.length - 1);
    const index = Math.min(palette.length - 2, Math.floor(position)), fraction = position - index;
    return "rgb(" + palette[index].map((channel, component) => Math.round(channel + fraction * (palette[index + 1][component] - channel))).join(",") + ")";
  }

  function mount(container, spec) {
    let width = 640, height = 360;
    let plotWidth = width - pad.left - pad.right, plotHeight = height - pad.top - pad.bottom;
    const card = document.createElement("article");
    card.className = "interactive-plot";
    const heading = document.createElement("div"); heading.className = "plot-heading";
    const title = document.createElement("h3"); title.textContent = spec.title;
    const toolbar = document.createElement("div"); toolbar.className = "plot-toolbar"; toolbar.setAttribute("aria-label", spec.title + " controls");
    heading.append(title, toolbar);
    const surface = document.createElement("div"); surface.className = "plot-surface";
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("viewBox", `0 0 ${width} ${height}`);
    svg.setAttribute("role", "img"); svg.setAttribute("tabindex", "0");
    svg.setAttribute("aria-label", spec.title + ". Use plus and minus to zoom, arrow keys to pan, and zero to reset.");
    const tooltip = document.createElement("div"); tooltip.className = "plot-tooltip"; tooltip.hidden = true; tooltip.setAttribute("role", "tooltip");
    surface.append(svg, tooltip);
    const legend = document.createElement("div"); legend.className = "plot-legend";
    const caption = document.createElement("p"); caption.className = "chart-caption"; caption.textContent = spec.caption || "";
    const help = document.createElement("p"); help.className = "plot-help"; help.textContent = "Zoom, then drag to pan · focus + scroll or Ctrl/⌘ + scroll to zoom · double-click to reset";
    card.append(heading, legend, surface, caption, help);
    container.replaceChildren(card);
    const id = "qc-plot-" + nextId++;
    const domain = {x: [...spec.x], y: [...spec.y]};
    for (const axis of ["x", "y"]) if (!(domain[axis][1] > domain[axis][0])) domain[axis][1] = domain[axis][0] + 1;
    const previous = spec.keepView ? views.get(container)?.() : null;
    let view = previous ? clampView(previous, domain) : {x: [...domain.x], y: [...domain.y]}, drag = null, frame = null;
    views.set(container, () => view);
    let points = [];
    const hidden = new Set();

    function button(label, text, handler) {
      const control = document.createElement("button"); control.type = "button";
      control.textContent = text; control.title = label; control.setAttribute("aria-label", label);
      control.addEventListener("click", handler); toolbar.append(control);
      return control;
    }

    function redraw() {
      const theme = SCTheme.colors();
      const expanded = document.fullscreenElement === card || card.closest(".plot-dialog");
      width = Math.max(320, surface.clientWidth || 640);
      height = expanded ? Math.max(280, surface.clientHeight || 500) : Math.max(270, Math.min(400, width * .56));
      plotWidth = width - pad.left - pad.right; plotHeight = height - pad.top - pad.bottom;
      svg.setAttribute("viewBox", `0 0 ${width} ${height}`);
      const sx = (value) => pad.left + (value - view.x[0]) / (view.x[1] - view.x[0]) * plotWidth;
      const sy = (value) => pad.top + plotHeight - (value - view.y[0]) / (view.y[1] - view.y[0]) * plotHeight;
      const labelX = spec.xFormat || number, labelY = spec.yFormat || number;
      let axes = "", marks = "";
      points = [];
      const mark = (markup, detail) => {
        const index = points.push(detail) - 1;
        return markup.replace(/^(<\w+)/, `$1 data-point="${index}"`);
      };
      for (const value of ticks(...view.x)) {
        const x = sx(value);
        axes += `<line x1="${x}" x2="${x}" y1="${pad.top}" y2="${pad.top + plotHeight}" stroke="${theme.grid}"/><text x="${x}" y="${pad.top + plotHeight + 23}" text-anchor="middle">${escape(labelX(value))}</text>`;
      }
      for (const value of ticks(...view.y)) {
        const y = sy(value);
        axes += `<line x1="${pad.left}" x2="${pad.left + plotWidth}" y1="${y}" y2="${y}" stroke="${theme.grid}"/><text x="${pad.left - 12}" y="${y + 4}" text-anchor="end">${escape(labelY(value))}</text>`;
      }
      if (spec.type === "histogram") {
        for (let seriesIndex = 0; seriesIndex < spec.series.length; seriesIndex++) {
          if (hidden.has(seriesIndex)) continue;
          const series = spec.series[seriesIndex];
          for (let index = 0; index < series.counts.length; index++) {
            const count = series.counts[index], left = spec.edges[index], right = spec.edges[index + 1];
            if (!count || right < view.x[0] || left > view.x[1]) continue;
            const margin = seriesIndex ? .14 * (sx(right) - sx(left)) : .5;
            const rect = `<rect x="${sx(left) + margin}" y="${sy(count)}" width="${Math.max(.1, sx(right) - sx(left) - 2 * margin)}" height="${Math.max(0, sy(0) - sy(count))}" fill="${series.color || colors[seriesIndex]}" opacity="${seriesIndex ? .88 : .72}"/>`;
            const range = spec.rangeFormat ? spec.rangeFormat(left, right) : `${number(left)} – ${number(right)}`;
            marks += mark(rect, `${series.name}\nBin range: ${range}\n${spec.yLabel}: ${number(count)}`);
          }
        }
        for (const limit of spec.limits || []) if (limit.value !== null && limit.value !== undefined) {
          marks += `<line x1="${sx(limit.value)}" x2="${sx(limit.value)}" y1="${pad.top}" y2="${pad.top + plotHeight}" stroke="${theme.threshold}" stroke-width="2" stroke-dasharray="6 4"/><text x="${sx(limit.value) + 6}" y="${pad.top + 14}" fill="${theme.threshold}">${escape(limit.label)} ${escape(number(limit.value))}</text>`;
        }
      } else if (spec.type === "density") {
        const peak = spec.colorMax ?? Math.max(...spec.values.flat(), 0);
        for (let x = 0; x < spec.counts.length; x++) for (let y = 0; y < spec.counts[x].length; y++) {
          const count = spec.counts[x][y];
          if (!count) continue;
          const value = spec.values[x][y], scaled = spec.linearColor ? value / (peak || 1) : Math.log1p(value) / (Math.log1p(peak) || 1);
          const rect = `<rect x="${sx(spec.xedges[x])}" y="${sy(spec.yedges[y + 1])}" width="${Math.max(0, sx(spec.xedges[x + 1]) - sx(spec.xedges[x])) + .2}" height="${Math.max(0, sy(spec.yedges[y]) - sy(spec.yedges[y + 1])) + .2}" fill="${color(scaled)}"/>`;
          marks += mark(rect, `Cells in tile: ${number(count)}\n${spec.valueLabel}: ${number(value)}\n${spec.xLabel}: ${number(spec.xedges[x])} – ${number(spec.xedges[x + 1])}\n${spec.yLabel}: ${number(spec.yedges[y])} – ${number(spec.yedges[y + 1])}`);
        }
      } else if (spec.type === "line") {
        marks += `<polyline points="${spec.points.map((point) => `${sx(point.x)},${sy(point.y)}`).join(" ")}" fill="none" stroke="#2563eb" stroke-width="2.3"/>`;
        for (const point of spec.points) marks += mark(`<circle cx="${sx(point.x)}" cy="${sy(point.y)}" r="5" fill="#2563eb" fill-opacity=".04" stroke="none"/>`, point.label || `${spec.xLabel}: ${number(point.x)}\n${spec.yLabel}: ${number(point.y)}`);
      }
      svg.innerHTML = `<title>${escape(spec.title)}</title><desc>${escape(spec.caption || "")}</desc><defs><clipPath id="${id}"><rect x="${pad.left}" y="${pad.top}" width="${plotWidth}" height="${plotHeight}"/></clipPath></defs><rect width="${width}" height="${height}" fill="${theme.background}"/><g font-family="system-ui,sans-serif" font-size="11" fill="${theme.muted}">${axes}<path d="M${pad.left} ${pad.top}V${pad.top + plotHeight}H${pad.left + plotWidth}" fill="none" stroke="${theme.border}"/><text x="${pad.left + plotWidth / 2}" y="${height - 10}" text-anchor="middle" fill="${theme.text}" font-size="12">${escape(spec.xLabel)}</text><text transform="translate(18 ${pad.top + plotHeight / 2}) rotate(-90)" text-anchor="middle" fill="${theme.text}" font-size="12">${escape(spec.yLabel)}</text><g clip-path="url(#${id})">${marks}</g></g>`;
    }

    function schedule() {
      tooltip.hidden = true;
      if (frame !== null) return;
      frame = requestAnimationFrame(() => { frame = null; redraw(); });
    }

    function reset() { view = {x: [...domain.x], y: [...domain.y]}; schedule(); }
    function zoom(factor, anchor) { view = zoomView(view, domain, factor, anchor); schedule(); }
    function position(event) {
      const point = svg.createSVGPoint(); point.x = event.clientX; point.y = event.clientY;
      const matrix = svg.getScreenCTM();
      return matrix ? point.matrixTransform(matrix.inverse()) : {x: pad.left + plotWidth / 2, y: pad.top + plotHeight / 2};
    }

    button("Zoom in", "+", () => zoom(1.6));
    button("Zoom out", "−", () => zoom(1 / 1.6));
    button("Reset view", "Reset", reset);
    button("Download current view as SVG", "SVG ↓", () => {
      const theme = SCTheme.colors();
      const copy = svg.cloneNode(true); copy.setAttribute("xmlns", "http://www.w3.org/2000/svg"); copy.removeAttribute("tabindex");
      copy.setAttribute("viewBox", `0 0 ${width} ${height + 90}`);
      let key = `<rect x="0" y="${height}" width="${width}" height="90" fill="${theme.background}"/><g font-family="system-ui,sans-serif" font-size="12" fill="${theme.text}"><text x="${pad.left}" y="${height + 22}">${escape(spec.title)}</text>`;
      const legendColumns = Math.max(1, Math.floor((width - pad.left - pad.right) / 210));
      if (spec.series) key += spec.series.map((series, index) => ({series, index})).filter(({index}) => !hidden.has(index)).map(({series, index}, position) => `<rect x="${pad.left + position % legendColumns * 210}" y="${height + 38 + Math.floor(position / legendColumns) * 18}" width="12" height="12" fill="${series.color || colors[index]}"/><text x="${pad.left + 20 + position % legendColumns * 210}" y="${height + 49 + Math.floor(position / legendColumns) * 18}">${escape(series.name)}</text>`).join("");
      if (spec.type === "density") {
        const peak = spec.colorMax ?? Math.max(...spec.values.flat(), 0);
        key += `<defs><linearGradient id="${id}-scale">${[0, .25, .5, .75, 1].map((stop) => `<stop offset="${stop}" stop-color="${color(peak ? stop : 0)}"/>`).join("")}</linearGradient></defs><text x="${pad.left}" y="${height + 43}">${escape(spec.valueLabel)}</text><rect x="${pad.left}" y="${height + 51}" width="140" height="10" fill="url(#${id}-scale)"/><text x="${pad.left + 155}" y="${height + 61}">0 – ${escape(number(peak))}</text><text x="${pad.left}" y="${height + 79}" font-size="10">${spec.linearColor ? "Linear colour scale" : "Log colour scale"}</text>`;
      }
      copy.innerHTML += key + "</g>";
      const url = URL.createObjectURL(new Blob([new XMLSerializer().serializeToString(copy)], {type: "image/svg+xml;charset=utf-8"}));
      const link = document.createElement("a"); link.href = url; link.download = spec.title.replace(/[^\w-]+/g, "-").slice(0, 90) + ".svg";
      document.body.append(link); link.click(); link.remove(); setTimeout(() => URL.revokeObjectURL(url), 1000);
    });
    const expand = button("Fullscreen chart; press Escape to close", "Expand", async () => {
      const expanded = card.closest(".plot-dialog");
      if (expanded) { expanded.close(); return; }
      if (document.fullscreenElement === card) { await document.exitFullscreen(); schedule(); return; }
      if (!window.scAnalyst && card.requestFullscreen) {
        try { await card.requestFullscreen(); schedule(); return; } catch (_) { /* Use an expanded dialog when fullscreen is unavailable. */ }
      }
      const placeholder = document.createElement("span"), dialog = document.createElement("dialog");
      dialog.className = "plot-dialog"; card.replaceWith(placeholder);
      const close = document.createElement("button"); close.textContent = "Close expanded chart"; close.type = "button"; close.className = "dialog-close";
      close.addEventListener("click", () => dialog.close()); dialog.append(close, card); document.body.append(dialog);
      dialog.addEventListener("close", () => { if (placeholder.isConnected) { placeholder.replaceWith(card); schedule(); } dialog.remove(); }, {once: true});
      dialog.showModal(); schedule();
    });
    if (spec.menuControls) {
      const menu = document.createElement("details"); menu.className = "chart-menu";
      const summary = document.createElement("summary"); summary.textContent = "Tools";
      const controls = document.createElement("div");
      for (const control of [...toolbar.children]) if (control !== expand) controls.append(control);
      menu.append(summary, controls); toolbar.append(menu);
      menu.addEventListener("keydown", (event) => { if (event.key === "Escape") { event.preventDefault(); menu.open = false; summary.focus(); } });
      controls.addEventListener("click", () => { menu.open = false; });
    }
    if (spec.series) spec.series.forEach((series, index) => {
      const toggle = document.createElement("button"); toggle.type = "button"; toggle.className = "series-toggle"; toggle.textContent = series.name;
      toggle.style.setProperty("--series-color", series.color || colors[index]); toggle.setAttribute("aria-pressed", "true");
      toggle.addEventListener("click", () => { hidden.has(index) ? hidden.delete(index) : hidden.add(index); toggle.setAttribute("aria-pressed", String(!hidden.has(index))); schedule(); });
      legend.append(toggle);
    });
    if (spec.type === "density") {
      const peak = spec.colorMax ?? Math.max(...spec.values.flat(), 0), bar = document.createElement("span"); bar.className = "color-scale";
      if (!peak) bar.style.background = color(0);
      const text = document.createElement("span"); text.textContent = `${spec.valueLabel}: 0 – ${number(peak)}${spec.linearColor ? "" : " · log colour scale"}`;
      legend.append(bar, text);
    }
    svg.addEventListener("wheel", (event) => {
      if (!event.ctrlKey && !event.metaKey && document.activeElement !== svg) return;
      event.preventDefault(); const point = position(event);
      zoom(Math.exp(Math.max(-.7, Math.min(.7, -event.deltaY * .002))), {x: (point.x - pad.left) / plotWidth, y: 1 - (point.y - pad.top) / plotHeight});
    }, {passive: false});
    svg.addEventListener("pointerdown", (event) => {
      if (event.button !== 0) return;
      svg.focus({preventScroll: true}); svg.setPointerCapture(event.pointerId); drag = position(event); tooltip.hidden = true;
    });
    svg.addEventListener("pointermove", (event) => {
      if (drag) {
        const point = position(event);
        view = panView(view, domain, -(point.x - drag.x) / plotWidth * (view.x[1] - view.x[0]), (point.y - drag.y) / plotHeight * (view.y[1] - view.y[0]));
        drag = point; schedule(); return;
      }
      const target = event.target.closest("[data-point]");
      if (!target) { tooltip.hidden = true; return; }
      tooltip.textContent = points[Number(target.dataset.point)]; tooltip.hidden = false;
      const bounds = surface.getBoundingClientRect();
      tooltip.style.left = Math.max(4, Math.min(event.clientX - bounds.left + 12, bounds.width - tooltip.offsetWidth - 8)) + "px";
      tooltip.style.top = Math.max(4, Math.min(event.clientY - bounds.top + 14, bounds.height - tooltip.offsetHeight - 8)) + "px";
    });
    for (const name of ["pointerup", "pointercancel", "lostpointercapture"]) svg.addEventListener(name, () => { drag = null; });
    svg.addEventListener("pointerleave", () => { tooltip.hidden = true; });
    svg.addEventListener("dblclick", reset);
    card.addEventListener("fullscreenchange", schedule);
    svg.addEventListener("keydown", (event) => {
      if (event.ctrlKey || event.metaKey || event.altKey) return;
      if (event.key === "+" || event.key === "=") zoom(1.6);
      else if (event.key === "-") zoom(1 / 1.6);
      else if (event.key === "0" || event.key === "Home") reset();
      else if (["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown"].includes(event.key)) {
        view = panView(view, domain, (event.key === "ArrowLeft" ? -.1 : event.key === "ArrowRight" ? .1 : 0) * (view.x[1] - view.x[0]), (event.key === "ArrowDown" ? -.1 : event.key === "ArrowUp" ? .1 : 0) * (view.y[1] - view.y[0])); schedule();
      } else return;
      event.preventDefault();
    });
    for (const plot of mounted) if (!plot.card.isConnected) mounted.delete(plot);
    mounted.add({card, schedule});
    redraw();
    return card;
  }

  return {mount, zoomView, panView, commonThresholds};
})();
