"use strict";
(() => {
  const media = matchMedia("(prefers-color-scheme: dark)");
  const key = "agpm-theme";
  function apply() {
    const mode = localStorage.getItem(key) || "system";
    document.documentElement.dataset.theme = mode === "system" ? (media.matches ? "dark" : "light") : mode;
    for (const select of document.querySelectorAll(".theme-picker")) select.value = mode;
  }
  apply();
  media.addEventListener("change", apply);
  window.addEventListener("storage", apply);
  document.addEventListener("DOMContentLoaded", () => {
    for (const select of document.querySelectorAll(".theme-picker")) {
      select.innerHTML = '<option value="system">跟随系统</option><option value="light">浅色</option><option value="dark">深色</option>';
      select.onchange = () => {
        localStorage.setItem(key, select.value);
        apply();
      };
    }
    apply();
  });
})();
