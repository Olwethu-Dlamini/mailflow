// Light or dark: the system's choice unless this browser picked one. Loaded in <head> without
// `defer`, so the page is painted in the right colours from the first frame.
// <html data-theme> holds what is shown ("light" | "dark"); localStorage "mf-theme" holds the choice
// ("system" | "light" | "dark"). Every [data-theme-toggle] button steps System → Light → Dark.
(() => {
  const KEY = "mf-theme";
  const ORDER = ["system", "light", "dark"];
  const WORDS = { system: "Theme: as the system", light: "Theme: light", dark: "Theme: dark" };
  const ICONS = {
    system: '<rect x="3" y="4" width="18" height="12" rx="2"/><path d="M8 20h8M12 16v4"/>',
    light: '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/>',
    dark: '<path d="M20.5 14.5A8.5 8.5 0 0 1 9.5 3.5a8.5 8.5 0 1 0 11 11z"/>',
  };
  const system = matchMedia("(prefers-color-scheme: dark)");
  const read = () => {
    try {
      const saved = localStorage.getItem(KEY);
      return ORDER.includes(saved) ? saved : "system";
    } catch {
      return "system"; // storage blocked: follow the system
    }
  };
  let picked = read();
  const apply = () => {
    document.documentElement.dataset.theme = picked === "system" ? (system.matches ? "dark" : "light") : picked;
    for (const button of document.querySelectorAll("[data-theme-toggle]")) {
      button.title = `${WORDS[picked]} (click to change)`;
      button.setAttribute("aria-label", WORDS[picked]);
      button.innerHTML = `<svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${ICONS[picked]}</svg>`;
    }
  };
  apply();
  system.addEventListener("change", apply);
  addEventListener("storage", (event) => {
    if (event.key !== KEY) return;
    picked = read(); // another tab changed it
    apply();
  });
  document.addEventListener("DOMContentLoaded", apply);
  document.addEventListener("click", (event) => {
    if (!event.target.closest("[data-theme-toggle]")) return;
    picked = ORDER[(ORDER.indexOf(picked) + 1) % ORDER.length];
    try {
      localStorage.setItem(KEY, picked);
    } catch {
      // storage blocked: the choice lasts until the page is left
    }
    apply();
  });
})();
