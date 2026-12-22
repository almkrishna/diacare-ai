// Small page behaviours. The app works without JavaScript; this only makes it nicer.
(function () {
  "use strict";

  // ---- mobile navigation drawer
  var toggles = document.querySelectorAll("[data-nav-toggle]");
  var menuButton = document.querySelector("button[data-nav-toggle]");
  var sidebar = document.getElementById("sidebar");
  function setNav(open) {
    var wasOpen = document.body.classList.contains("nav-open");
    if (open === wasOpen) { return; }
    document.body.classList.toggle("nav-open", open);
    toggles.forEach(function (t) {
      if (t.hasAttribute("aria-expanded")) { t.setAttribute("aria-expanded", open ? "true" : "false"); }
    });
    // Keyboard and screen-reader users land in the menu when it opens and back on the button when it closes.
    var target = open ? sidebar && sidebar.querySelector("nav a") : menuButton;
    if (target) { target.focus(); }
  }
  toggles.forEach(function (t) {
    t.addEventListener("click", function () { setNav(!document.body.classList.contains("nav-open")); });
  });
  document.addEventListener("keydown", function (e) { if (e.key === "Escape") { setNav(false); } });

  // ---- light / dark
  var themeButton = document.querySelector("[data-theme-toggle]");
  if (themeButton) {
    themeButton.addEventListener("click", function () {
      var root = document.documentElement;
      var current = root.getAttribute("data-theme") ||
        (window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light");
      var next = current === "dark" ? "light" : "dark";
      root.setAttribute("data-theme", next);
      try { window.localStorage.setItem("diacare-theme", next); } catch (e) { /* not saved */ }
    });
  }

  // ---- confirm destructive actions, and ignore a second click while a form is being sent
  document.addEventListener("submit", function (e) {
    var form = e.target;
    var message = form.getAttribute("data-confirm");
    if (message && !window.confirm(message)) { e.preventDefault(); return; }
    if (form.hasAttribute("data-submitting")) { e.preventDefault(); return; }
    form.setAttribute("data-submitting", "");
  });
  window.addEventListener("pageshow", function () {
    document.querySelectorAll("form[data-submitting]").forEach(function (f) { f.removeAttribute("data-submitting"); });
  });

  // ---- lab rows: when a test is chosen, offer only the units that test can have
  var unitMap = document.querySelector("[data-test-units]");
  if (unitMap) {
    var units = JSON.parse(unitMap.getAttribute("data-test-units"));
    document.querySelectorAll("select[data-test-select]").forEach(function (testSelect) {
      var unitSelect = document.getElementById(testSelect.getAttribute("data-test-select"));
      if (!unitSelect) { return; }
      function sync(keep) {
        var allowed = units[testSelect.value];
        Array.prototype.forEach.call(unitSelect.options, function (opt) {
          opt.hidden = !!allowed && opt.value !== "" && allowed.indexOf(opt.value) < 0;
          opt.disabled = opt.hidden;
        });
        if (allowed && (allowed.indexOf(unitSelect.value) < 0 || !keep)) { unitSelect.value = allowed[0]; }
        if (!allowed && !keep) { unitSelect.value = ""; }   // test cleared: do not leave the previous test's unit behind
      }
      testSelect.addEventListener("change", function () { sync(false); });
      sync(true);
    });
  }

  // ---- profile: the pregnancies question does not apply to men
  var sex = document.getElementById("sex");
  var pregnancies = document.getElementById("pregnancies-field");
  if (sex && pregnancies) {
    var apply = function () { pregnancies.hidden = sex.value === "male"; };
    sex.addEventListener("change", apply);
    apply();
  }
})();
