// Quick switch between Desk and the staff web pages.
// Desk: a "Staff pages" button at the top left of the navbar, next to the logo.
// Web pages: a "Desk" button at the top left (see retail_menu.js), shown to Desk users only.
(function () {
  function addDeskButton() {
    if (document.querySelector(".rs-switch")) return true;
    var brand = document.querySelector(".navbar .navbar-brand, .navbar .navbar-home");
    if (!brand) return false;
    var a = document.createElement("a");
    a.className = "rs-switch btn btn-default btn-xs";
    a.href = "/staff";
    a.textContent = __("Staff pages");
    a.title = __("Open the staff web pages (clock in, shifts, tasks)");
    a.style.marginLeft = "8px";
    a.style.whiteSpace = "nowrap";
    brand.insertAdjacentElement("afterend", a);
    return true;
  }
  function tryAdd(n) {
    if (!addDeskButton() && n > 0) setTimeout(function () { tryAdd(n - 1); }, 300);
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", function () { tryAdd(20); });
  else tryAdd(20);
})();
