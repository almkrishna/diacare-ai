// Runs before the page paints, so a saved light/dark choice is applied without a flash.
(function () {
  try {
    var saved = window.localStorage.getItem("diacare-theme");
    if (saved === "light" || saved === "dark") {
      document.documentElement.setAttribute("data-theme", saved);
    }
  } catch (e) { /* storage unavailable: follow the system setting */ }
})();
