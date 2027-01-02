// Quick switch back to Desk, at the top left of every web page, for Desk users only.
// Its partner on Desk is desk_web_switch.js ("Staff pages").
(function () {
  function isDeskUser() { return /(?:^|;\s*)system_user=yes/.test(document.cookie); }
  function add() {
    if (!isDeskUser() || document.querySelector(".rs-switch")) return;
    if (document.getElementById("rs-display")) return; // the customer display faces the customer
    var a = document.createElement("a");
    a.className = "rs-switch rs-switch-web";
    a.href = "/app";
    a.textContent = "Desk";
    a.title = "Go to Desk";
    a.style.cssText = "padding:4px 12px;border-radius:6px;font-size:13px;font-weight:600;text-decoration:none;" +
      "background:var(--btn-default-bg);color:var(--text-color);border:1px solid var(--border-color);";
    var brand = document.querySelector(".navbar .navbar-brand");
    if (brand) {
      a.style.marginLeft = "10px"; a.style.display = "inline-block"; a.style.alignSelf = "center";
      brand.insertAdjacentElement("afterend", a);
    } else {
      a.style.position = "fixed"; a.style.top = "10px"; a.style.left = "10px"; a.style.zIndex = "1050";
      document.body.appendChild(a);
    }
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", add); else add();
})();
