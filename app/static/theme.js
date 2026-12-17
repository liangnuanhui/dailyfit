(() => {
  const storageKey = "dailyfit-theme";
  const media = matchMedia("(prefers-color-scheme: dark)");
  const root = document.documentElement;
  const themeColor = document.querySelector('meta[name="theme-color"]');

  function readPreference() {
    try {
      const value = localStorage.getItem(storageKey);
      return value === "light" || value === "dark" ? value : "auto";
    } catch {
      return "auto";
    }
  }

  let preference = readPreference();
  let buttons = [];

  function applyTheme() {
    const theme = preference === "auto" ? (media.matches ? "dark" : "light") : preference;
    root.dataset.themePref = preference;
    root.dataset.theme = theme;
    if (themeColor) themeColor.content = theme === "light" ? "#f4f7f2" : "#101411";
    buttons.forEach((button) => {
      button.setAttribute("aria-pressed", String(button.dataset.themeChoice === preference));
    });
  }

  applyTheme();
  if (media.addEventListener) media.addEventListener("change", applyTheme);
  else media.addListener(applyTheme);
  window.addEventListener("storage", (event) => {
    if (event.key !== null && event.key !== storageKey) return;
    preference = readPreference();
    applyTheme();
  });
  document.addEventListener("DOMContentLoaded", () => {
    buttons = document.querySelectorAll("[data-theme-choice]");
    buttons.forEach((button) => {
      button.addEventListener("click", () => {
        preference = button.dataset.themeChoice;
        try {
          localStorage.setItem(storageKey, preference);
        } catch {
          // The selected theme still applies until the page is closed or reloaded.
        }
        applyTheme();
      });
    });
    applyTheme();
  });
})();
