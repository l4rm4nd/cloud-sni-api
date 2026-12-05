// Applied before first paint to avoid a theme flash. Preference: "auto" (OS), "light" or "dark".
(() => {
  const mq = window.matchMedia("(prefers-color-scheme: light)");
  const apply = () => {
    const pref = localStorage.getItem("theme") || "auto";
    const theme = pref === "auto" ? (mq.matches ? "light" : "dark") : pref;
    document.documentElement.setAttribute("data-theme", theme);
    document.documentElement.setAttribute("data-bs-theme", theme);
  };
  apply();
  mq.addEventListener("change", apply);
  window.applyTheme = apply;
})();
