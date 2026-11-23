"use strict";

(() => {
  const sidebar = document.getElementById("workspace-navigation");
  const toggle = document.getElementById("toggle-navigation");
  const backdrop = document.getElementById("nav-backdrop");
  const close = document.getElementById("close-navigation");
  const main = document.querySelector("main");
  const header = document.querySelector(".topbar");
  const mobile = window.matchMedia("(max-width: 760px)");
  let collapsed = false, open = false;
  try { collapsed = (window.scAnalyst || localStorage).getItem("sc_analyst_sidebar") === "collapsed"; } catch (_) {}

  function render() {
    document.body.classList.toggle("nav-collapsed", collapsed);
    document.body.classList.toggle("nav-open", mobile.matches && open);
    sidebar.inert = mobile.matches && !open;
    main.inert = header.inert = mobile.matches && open;
    backdrop.hidden = !mobile.matches || !open;
    const expanded = mobile.matches ? open : !collapsed;
    toggle.setAttribute("aria-expanded", String(expanded));
    toggle.setAttribute("aria-label", expanded ? "Hide sidebar" : "Show sidebar");
    toggle.title = expanded ? "Hide sidebar" : "Show sidebar";
    window.dispatchEvent(new Event("resize"));
  }

  function dismiss(restoreFocus = true) {
    if (!open) return;
    open = false;
    render();
    if (restoreFocus) toggle.focus();
  }

  toggle.addEventListener("click", () => {
    if (mobile.matches) { open = true; render(); close.focus(); }
    else {
      collapsed = !collapsed;
      try { (window.scAnalyst || localStorage).setItem("sc_analyst_sidebar", collapsed ? "collapsed" : "expanded"); } catch (_) {}
      render();
    }
  });
  close.addEventListener("click", () => dismiss());
  backdrop.addEventListener("click", () => dismiss());
  sidebar.addEventListener("keydown", (event) => {
    if (!mobile.matches || !open) return;
    if (event.key === "Escape") { event.preventDefault(); dismiss(); }
    if (event.key === "Tab") {
      const items = [...sidebar.querySelectorAll("a[href],button:not([disabled])")].filter((item) => item.tabIndex >= 0 && item.getClientRects().length);
      const first = items[0], last = items.at(-1);
      if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus(); }
      else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); }
    }
  });
  sidebar.addEventListener("click", (event) => {
    if (!mobile.matches || !open || !event.target.closest("[role=tab],#new-run,.history-item")) return;
    dismiss(false);
    const title = main.querySelector("h1");
    title.tabIndex = -1;
    title.focus();
  });
  mobile.addEventListener("change", () => { open = false; render(); if (mobile.matches && sidebar.contains(document.activeElement)) toggle.focus(); });
  render();
})();
