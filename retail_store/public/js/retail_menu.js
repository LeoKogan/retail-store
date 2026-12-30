// The menu of the retail web pages folds behind a button on a phone.
document.addEventListener("click", function (event) {
  var toggle = event.target.closest && event.target.closest(".rs-menu-toggle");
  if (toggle) toggle.setAttribute("aria-expanded", String(toggle.getAttribute("aria-expanded") !== "true"));
});
