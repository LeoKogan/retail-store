// Quick switch between Desk and the staff web pages.
// Desk (v16): a "Staff pages" button at the top left, under the sidebar header.
// Web pages: a "Desk" button at the top left (web_desk_switch.js), shown to Desk users only.
(function () {
  function makeButton() {
    var a = document.createElement("a");
    a.className = "rs-switch btn btn-default btn-sm";
    a.href = "/staff";
    a.textContent = __("Staff pages");
    a.title = __("Open the staff web pages (clock in, shifts, tasks)");
    a.style.cssText = "display:block;margin:4px 8px 8px;text-align:center;white-space:nowrap;";
    return a;
  }
  function ensure() {
    if (document.querySelector(".rs-switch")) return;
    var header = document.querySelector(".body-sidebar-top .sidebar-header, .sidebar-header.shell-header");
    if (header) { header.insertAdjacentElement("afterend", makeButton()); return; }
    var top = document.querySelector(".body-sidebar-top");
    if (top) { top.insertAdjacentElement("afterbegin", makeButton()); return; }
    var brand = document.querySelector(".navbar .navbar-brand, .navbar .navbar-home");
    if (brand) { var b = makeButton(); b.style.cssText = "margin-left:8px;white-space:nowrap;"; brand.insertAdjacentElement("afterend", b); }
  }
  // The sidebar is redrawn when the page changes, so keep the button in place.
  setInterval(ensure, 1000);
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", ensure); else ensure();
})();
