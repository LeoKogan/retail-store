// Online shop: cart for guests, "Add to Cart" wording, and public navigation labels.
// - Product pages and listings call the Webshop cart, which refuses guests. Send
//   those calls to the shop cart, which works for guests and signed-in shoppers.
// - The navbar "Login" link is for consignors, so it reads "Consignor login".
//   Shoppers sign in or create an account from the cart and checkout instead.
// - The public storefront never shows Desk links to guests or website users.
(function () {
  var CART_METHODS = {
    "webshop.webshop.shopping_cart.cart.update_cart": "retail_store.webshop.cart.update_cart"
  };

  function reroute(options) {
    if (!options) return options;
    var method = options.method;
    if (!method && typeof options.url === "string") {
      var m = options.url.match(/\/api\/method\/([^?]+)/);
      if (m) method = decodeURIComponent(m[1]);
    }
    if (method && CART_METHODS[method]) {
      options.method = CART_METHODS[method];
      if (options.url) options.url = "/api/method/" + CART_METHODS[method];
    }
    return options;
  }

  function patchCalls() {
    if (!window.frappe || !frappe.call || frappe.call.__rsShop) return;
    var original = frappe.call;
    var wrapped = function (opts) {
      if (typeof opts === "string") return original.apply(this, arguments);
      return original.call(this, reroute(opts));
    };
    for (var k in original) wrapped[k] = original[k];
    wrapped.__rsShop = true;
    frappe.call = wrapped;
  }

  function isSystemUser() {
    return /(?:^|;\s*)system_user=yes/.test(document.cookie);
  }

  function tidyNavbar() {
    document.querySelectorAll('a.nav-link[href="/login"], a.btn-login-area[href^="/login"]').forEach(function (a) {
      if (a.textContent.trim() === "Login") a.textContent = "Consignor login";
    });
    document.querySelectorAll('a[href="/cart"]').forEach(function (a) {
      var li = a.closest("li");
      if (li) li.classList.remove("hidden");
    });
    if (!isSystemUser()) {
      document.querySelectorAll(".rs-switch, a[href='/app'], a[href^='/app/'], a[href='/desk'], a[href^='/desk/']").forEach(function (a) {
        if (a.closest(".navbar, .web-footer, footer, .page-header-actions-block")) a.remove();
      });
    }
    // Quote wording must never show in the shopper flow.
    document.querySelectorAll('a[href="/quotations"], a[href^="/quotations/"]').forEach(function (a) {
      a.setAttribute("href", "/orders");
      if (/quotation/i.test(a.textContent)) a.textContent = "Past orders";
    });
  }

  function relabelButtons() {
    document.querySelectorAll(".btn-add-to-cart").forEach(function (b) {
      if (/quote/i.test(b.textContent)) {
        b.childNodes.forEach(function (n) {
          if (n.nodeType === 3 && /quote/i.test(n.textContent)) n.textContent = "Add to Cart";
        });
        if (/add to quote/i.test(b.textContent)) b.lastChild.textContent = "Add to Cart";
      }
    });
    document.querySelectorAll(".btn-view-in-cart").forEach(function (a) {
      if (/quote/i.test(a.textContent)) a.textContent = "View in Cart";
      a.setAttribute("href", "/cart");
    });
  }

  function start() {
    patchCalls();
    tidyNavbar();
    relabelButtons();
    // Listings render product cards after load.
    var target = document.body;
    if (target && window.MutationObserver) {
      new MutationObserver(function () { tidyNavbar(); relabelButtons(); }).observe(target, { childList: true, subtree: true });
    }
  }

  patchCalls();
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start); else start();
})();
