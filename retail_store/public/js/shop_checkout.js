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
      document.querySelectorAll(".rs-switch, a[href='/app'], a[href^='/app/'], a[href='/desk'], a[href^='/desk/'], a[href='/third_party_apps']").forEach(function (a) {
        a.remove();
      });
      document.querySelectorAll(".dropdown-item, .nav-link, .item-link-text").forEach(function (el) {
        var text = (el.textContent || "").trim();
        if (text === "Apps" || text === "Desktop" || text === "Manage 3rd party apps") {
          var row = el.closest("a, li, .portal-section") || el;
          row.remove();
        }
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


  // Webshop's own cart script sends guests to /login before any server call,
  // and hides the cart count for guests. Use the shop cart for everyone.
  function cartError(r) {
    var msg = "Please check the quantity and try again.";
    try {
      var msgs = JSON.parse((r && r.responseJSON && r.responseJSON._server_messages) || "[]").map(function (m) { return JSON.parse(m).message; });
      if (msgs.length) msg = msgs.join(" ");
    } catch (e) {}
    if (window.frappe && frappe.msgprint) frappe.msgprint(msg);
    else window.alert(msg);
  }

  function guestCartCall(item_code, qty, done) {
    return frappe.call({
      type: "POST",
      method: "retail_store.webshop.cart.update_cart",
      args: { item_code: item_code, qty: qty },
      callback: function (r) { if (done) done(r); },
      error: cartError
    });
  }

  function refreshCount() {
    if (!window.frappe || !frappe.call) return;
    frappe.call({ method: "retail_store.webshop.cart.cart_count", callback: function (r) {
      var n = parseInt(r.message || 0, 10);
      document.cookie = "cart_count=" + n + "; path=/";
      document.querySelectorAll("#cart-count").forEach(function (el) { el.textContent = n; });
      document.querySelectorAll(".shopping-cart").forEach(function (el) {
        el.classList.remove("hidden");
        el.style.display = "";
      });
      document.querySelectorAll(".cart-icon").forEach(function (el) {
        el.style.display = n ? "inline" : "";
      });
    }});
  }

  function selectedQty() {
    var input = document.querySelector(".rs-product-qty");
    var qty = input ? parseInt(input.value || "1", 10) : 1;
    return qty > 0 ? qty : 1;
  }

  function addQtySelector() {
    if (document.querySelector(".rs-product-qty")) return;
    var btn = document.querySelector(".btn-add-to-cart, .btn-configure");
    if (!btn || !btn.parentNode) return;
    var wrap = document.createElement("label");
    wrap.className = "rs-qty-wrap mr-2 mb-0";
    wrap.innerHTML = 'Qty <input type="number" min="1" value="1" class="form-control rs-product-qty" aria-label="Quantity">';
    btn.parentNode.insertBefore(wrap, btn);
  }

  function patchFileUploader() {
    if (!window.frappe || !frappe.require || frappe.require.__rsAbs) return;
    var original = frappe.require;
    frappe.require = function (path) {
      if (typeof path === "string" && path.indexOf("/") === -1 && /\.bundle\.js$/.test(path)) {
        var mapped = (frappe.bundled_assets && frappe.bundled_assets[path]) || ("/assets/frappe/dist/js/" + path);
        path = mapped;
      }
      return original.call(this, path);
    };
    frappe.require.__rsAbs = true;
  }

  function patchGuestCart() {
    var sc = window.webshop && webshop.webshop && webshop.webshop.shopping_cart;
    if (!sc || sc.__rsGuestCart) return !!sc;
    sc.__rsGuestCart = true;
    var originalCount = sc.set_cart_count;
    sc.update_cart = function (opts) {
      opts = opts || {};
      if (sc.freeze) sc.freeze();
      var qty = document.querySelector(".rs-product-qty") ? selectedQty() : (opts.qty || 1);
      return guestCartCall(opts.item_code, qty, function (r) {
        if (sc.unfreeze) sc.unfreeze();
        refreshCount();
        if (opts.callback) opts.callback(r);
      });
    };
    sc.set_cart_count = function () {
      if (originalCount) { try { originalCount.apply(sc, arguments); } catch (e) {} }
      refreshCount();
    };
    // Product cards in listings.
    if (window.jQuery) {
      jQuery(function () {
        jQuery(".page_content").off("click", ".btn-add-to-cart-list").on("click", ".btn-add-to-cart-list", function (e) {
          var $btn = jQuery(e.currentTarget);
          $btn.prop("disabled", true);
          guestCartCall($btn.data("item-code"), 1, function () {
            $btn.prop("disabled", false);
            $btn.addClass("hidden");
            $btn.closest(".cart-action-container").addClass("d-flex");
            $btn.parent().find(".go-to-cart, .go-to-cart-grid").removeClass("hidden").attr("href", "/cart");
            $btn.parent().find(".cart-indicator").removeClass("hidden");
            refreshCount();
          });
        });
      });
    }
    refreshCount();
    return true;
  }

  function start() {
    patchCalls();
    patchFileUploader();
    addQtySelector();
    if (!patchGuestCart()) {
      var tries = 0;
      var timer = setInterval(function () { if (patchGuestCart() || ++tries > 40) clearInterval(timer); }, 250);
    }
    tidyNavbar();
    relabelButtons();
    // Listings render product cards after load.
    var target = document.body;
    if (target && window.MutationObserver) {
      new MutationObserver(function () { tidyNavbar(); relabelButtons(); addQtySelector(); }).observe(target, { childList: true, subtree: true });
    }
  }

  patchCalls();
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start); else start();
})();
