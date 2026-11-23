"use strict";

fetch("/api/app").then(response => response.ok ? response.json() : null).then(info => {
  if (!info) return;
  for (const label of document.querySelectorAll("[data-app-version]")) {
    label.textContent = "v" + info.version;
    label.title = info.name + " " + info.version;
  }
  if (info.desktop) {
    const hint = document.getElementById("input-location-hint");
    if (hint) hint.textContent = "Browse for a count matrix or a 10x folder on your computer. Raw integer counts · 10x, AnnData, CSV or TSV. CSV/TSV uses cells as rows.";
    const path = document.getElementById("input-path");
    if (path) path.placeholder = "Choose a count matrix or 10x folder";
    const metadata = document.getElementById("metadata-path");
    if (metadata) {
      const group = document.createElement("div"); group.className = "input-group";
      metadata.after(group); group.append(metadata);
      const button = document.createElement("button"); button.type = "button"; button.textContent = "Browse";
      button.addEventListener("click", () => browse("", metadata).catch(error => message(error.message)));
      group.append(button);
    }
  }
}).catch(() => {});
