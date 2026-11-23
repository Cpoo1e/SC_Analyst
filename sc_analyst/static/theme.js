"use strict";

const SCTheme = (() => {
  const key = "sc_analyst_theme";
  const system = window.matchMedia("(prefers-color-scheme: dark)");
  let preference = null;
  try { preference = (window.scAnalyst || localStorage).getItem(key); } catch (_) {}
  if (!["light", "dark"].includes(preference)) preference = null;

  function apply(theme) {
    document.documentElement.dataset.theme = theme;
    const button = document.getElementById("theme-toggle");
    if (button) {
      button.setAttribute("aria-pressed", String(theme === "dark"));
      button.setAttribute("aria-label", "Dark mode");
      button.textContent = "Dark mode";
      button.title = `Switch to ${theme === "dark" ? "light" : "dark"} mode`;
    }
    document.dispatchEvent(new Event("sc-theme-change"));
  }

  function toggle() {
    preference = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
    try { (window.scAnalyst || localStorage).setItem(key, preference); } catch (_) {}
    apply(preference);
  }

  function colors() {
    const style = getComputedStyle(document.documentElement);
    const value = (name) => style.getPropertyValue("--" + name).trim();
    return {background: value("surface"), text: value("text"), muted: value("muted"), grid: value("plot-grid"),
      border: value("border"), threshold: value("threshold"), selection: value("plot-selection"), selectionFill: value("plot-selection-fill")};
  }

  apply(preference || (system.matches ? "dark" : "light"));
  document.addEventListener("DOMContentLoaded", () => {
    apply(document.documentElement.dataset.theme);
    document.getElementById("theme-toggle")?.addEventListener("click", toggle);
  });
  system.addEventListener("change", () => { if (!preference) apply(system.matches ? "dark" : "light"); });
  window.addEventListener("storage", (event) => {
    if (event.key !== key && event.key !== null) return;
    preference = ["light", "dark"].includes(event.newValue) ? event.newValue : null;
    apply(preference || (system.matches ? "dark" : "light"));
  });
  return {colors};
})();
