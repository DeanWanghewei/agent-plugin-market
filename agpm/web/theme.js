"use strict";
(() => {
  const media = matchMedia("(prefers-color-scheme: dark)");
  const key = "agpm-theme";
  const modes = {
    system: ["跟随系统", '<rect x="3" y="4" width="18" height="13" rx="2"/><path d="M12 17v4m-4 0h8"/>'],
    light: ["浅色", '<circle cx="12" cy="12" r="4"/><path d="M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1.5 1.5m11 11L19 19M5 19l1.5-1.5m11-11L19 5"/>'],
    dark: ["深色", '<path d="M21 13A9 9 0 0 1 11 3a9 9 0 1 0 10 10Z"/>'],
  };
  const icon = mode => `<svg aria-hidden="true" viewBox="0 0 24 24" width="19" height="19"
    fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round">${modes[mode][1]}</svg>`;
  function apply() {
    const saved = localStorage.getItem(key);
    const mode = Object.hasOwn(modes, saved) ? saved : "system";
    document.documentElement.dataset.theme = mode === "system" ? (media.matches ? "dark" : "light") : mode;
    for (const trigger of document.querySelectorAll(".theme-picker summary")) {
      trigger.innerHTML = icon(mode);
      trigger.title = "主题 · " + modes[mode][0];
      trigger.setAttribute("aria-label", trigger.title);
      for (const button of trigger.parentElement.querySelectorAll("button")) {
        button.setAttribute("aria-pressed", String(button.dataset.themeMode === mode));
      }
    }
  }
  apply();
  media.addEventListener("change", apply);
  window.addEventListener("storage", apply);
  document.addEventListener("DOMContentLoaded", () => {
    for (const picker of document.querySelectorAll(".theme-picker")) {
      picker.innerHTML = `<summary></summary><div class="popup">${Object.keys(modes).map(mode =>
        `<button data-theme-mode="${mode}">${icon(mode)}${modes[mode][0]}</button>`).join("")}</div>`;
      picker.onclick = event => {
        const button = event.target.closest("button");
        if (!button) return;
        localStorage.setItem(key, button.dataset.themeMode);
        apply();
        picker.open = false;
        picker.querySelector("summary").focus();
      };
    }
    apply();
  });

  // Shared keyboard and dismissal behavior for account and theme disclosures.
  function dismiss(event) {
    for (const menu of document.querySelectorAll("details.menu[open]")) {
      if (!menu.contains(event.target)) menu.open = false;
    }
  }
  document.addEventListener("click", dismiss);
  document.addEventListener("focusin", dismiss);
  document.addEventListener("keydown", event => {
    const menu = document.querySelector("details.menu[open]");
    if (event.key === "Escape" && menu) {
      menu.open = false;
      menu.querySelector("summary").focus();
    }
  });
})();
