/**
 * Retail store presentation helpers for standard ERPNext POS.
 *
 * Business intent: keep scan-into-search, cart-on-the-right behaviour, and
 * only change how the screen feels. This script:
 *   - tags the POS route with body.retail-pos-ui so the CSS applies
 *   - relabels the Checkout button to "Pay" plus the current total (visual
 *     only; the click still runs ERPNext checkout)
 *   - puts focus back on the search / scan field after each cart change,
 *     unless the cashier is typing in another field
 *   - says "Refund" instead of "Pay" on returns
 *   - stops Enter in another field (discount, quantity, customer) from adding
 *     the item that is still in the search box a second time
 *   - shows the standard item results in the left pane while the search
 *     box has text, so a partial query (e.g. THC-HWCT) is clickable;
 *     an exact SKU/barcode still auto-adds when POS Settings say so
 *
 * It does not submit payments, change prices, or patch erpnext core files.
 *
 * Loaded through page_js for "point-of-sale" (retail/hooks.py). Its route
 * listeners stay registered afterwards, so the restyle switches off when the
 * cashier leaves the POS and back on when they return. Guarded so a second
 * load is harmless.
 *
 * Toggle / rollback (also documented in retail/hooks.py):
 *   localStorage.retail_pos_style = "off"       // disable the restyle
 *   localStorage.retail_pos_show_grid = "1"     // always show item tiles
 *   (partial search also reveals the results list automatically)
 */
(() => {
	if (window.__retail_pos_retail_init) {
		return;
	}
	window.__retail_pos_retail_init = true;

	const STYLE_OFF_KEY = "retail_pos_style";
	const SHOW_GRID_KEY = "retail_pos_show_grid";

	function isPosRoute() {
		try {
			if (typeof frappe !== "undefined" && frappe.get_route_str) {
				return frappe.get_route_str() === "point-of-sale";
			}
		} catch (e) {
			/* ignore */
		}
		return (window.location.pathname || "").indexOf("/point-of-sale") !== -1;
	}

	function styleEnabled() {
		try {
			return localStorage.getItem(STYLE_OFF_KEY) !== "off";
		} catch (e) {
			return true;
		}
	}

	function showGrid() {
		try {
			return localStorage.getItem(SHOW_GRID_KEY) === "1";
		} catch (e) {
			return false;
		}
	}

	function applyBodyClass() {
		const on = isPosRoute() && styleEnabled();
		document.body.classList.toggle("retail-pos-ui", on);
		document.body.classList.toggle("retail-pos-show-grid", on && showGrid());
		if (!on) {
			document.body.classList.remove("retail-pos-searching");
		} else {
			applySearchResultsVisibility();
		}
		return on;
	}

	// The item grid is hidden by default to emphasize the scan/search bar
	// and the cart on the right.
	// Standard POS still renders matches into .items-container; when
	// the search box has a term we un-hide that list so cashiers can
	// click a partial match. Clearing the box hides it again.
	function applySearchResultsVisibility() {
		if (!document.body.classList.contains("retail-pos-ui")) {
			document.body.classList.remove("retail-pos-searching");
			return;
		}
		const input = searchInput();
		const hasTerm = !!(input && String(input.value || "").trim());
		document.body.classList.toggle("retail-pos-searching", hasTerm);
	}

	function searchInput() {
		return document.querySelector(
			".point-of-sale-app .items-selector .search-field input, " +
				".point-of-sale-app .items-selector .search-field .form-control"
		);
	}

	function focusSearch() {
		const input = searchInput();
		if (!input || input === document.activeElement) {
			return;
		}
		// Never take focus from a field the cashier is typing in (quantity,
		// rate and discount in the item details panel, the cart discount,
		// customer search, payment amounts) or from any dialog. Only pull it
		// back when nothing editable has focus, e.g. after a button click.
		const active = document.activeElement;
		if (active && active !== document.body) {
			if (active.closest && active.closest(".modal")) {
				return;
			}
			const tag = (active.tagName || "").toLowerCase();
			if (
				tag === "input" ||
				tag === "textarea" ||
				tag === "select" ||
				active.isContentEditable
			) {
				return;
			}
		}
		try {
			input.focus({ preventScroll: true });
			if (typeof input.select === "function") {
				input.select();
			}
		} catch (e) {
			/* ignore */
		}
	}

	function currentGrandTotal() {
		const box = document.querySelector(
			".customer-cart-container .grand-total-container"
		);
		if (!box) {
			return "";
		}
		const parts = Array.from(box.querySelectorAll("div, span"))
			.map((el) => (el.textContent || "").trim())
			.filter(Boolean);
		// The value is the last piece ("$31.50" or "31.50").
		return parts.length ? parts[parts.length - 1] : (box.textContent || "").trim();
	}

	function relabelPayButtons() {
		if (!document.body.classList.contains("retail-pos-ui")) {
			return;
		}
		const total = currentGrandTotal();
		const isZero = /^0(\.0+)?$/.test(total.replace(/[^\d.]/g, ""));
		// Returns carry a negative grand total: say Refund, not Pay.
		const isRefund = /^\s*(-|\u2212|\()/.test(total) || /-\s*[\d.,]+\s*$/.test(total);
		const word = isRefund ? __("Refund") : __("Pay");
		const label = total && !isZero ? word + "  " + total.replace(/[-\u2212()]/g, "").trim() : word;
		document
			.querySelectorAll(
				".customer-cart-container .cart-totals-section > .checkout-btn, " +
					".customer-cart-container .numpad-section > .checkout-btn"
			)
			.forEach((btn) => {
				if (btn.dataset.lsPayLabel !== label) {
					btn.textContent = label;
					btn.dataset.lsPayLabel = label;
				}
			});
	}

	let searchFocusTimer = null;
	function scheduleSearchFocus() {
		clearTimeout(searchFocusTimer);
		searchFocusTimer = setTimeout(focusSearch, 80);
	}

	let cartObserver = null;
	function watchCart() {
		if (cartObserver) {
			cartObserver.disconnect();
			cartObserver = null;
		}
		const cart = document.querySelector(
			".point-of-sale-app .cart-items-section, .point-of-sale-app .cart-totals-section"
		);
		if (!cart) {
			return;
		}
		cartObserver = new MutationObserver(() => {
			relabelPayButtons();
			applySearchResultsVisibility();
			scheduleSearchFocus();
		});
		const root = document.querySelector(".point-of-sale-app");
		if (root) {
			cartObserver.observe(root, {
				childList: true,
				subtree: true,
				characterData: true,
			});
		}
		relabelPayButtons();
		scheduleSearchFocus();
	}

	// The POS app is drawn only after the register is opened, which can take
	// any amount of time (the opening dialog waits for the cashier). Watch
	// the page until the cart exists instead of guessing with timers.
	let appWaiter = null;
	function stopWaiting() {
		if (appWaiter) {
			appWaiter.disconnect();
			appWaiter = null;
		}
	}

	function cartReady() {
		return !!document.querySelector(
			".point-of-sale-app .cart-items-section, .point-of-sale-app .cart-totals-section"
		);
	}

	function boot() {
		if (!applyBodyClass()) {
			stopWaiting();
			if (cartObserver) {
				cartObserver.disconnect();
				cartObserver = null;
			}
			return;
		}
		if (cartReady()) {
			stopWaiting();
			watchCart();
			return;
		}
		if (!appWaiter) {
			appWaiter = new MutationObserver(() => {
				if (!isPosRoute()) {
					stopWaiting();
				} else if (cartReady()) {
					stopWaiting();
					watchCart();
				}
			});
			appWaiter.observe(document.body, { childList: true, subtree: true });
		}
	}

	function onRoute() {
		setTimeout(boot, 50);
	}

	if (document.readyState === "loading") {
		document.addEventListener("DOMContentLoaded", onRoute);
	} else {
		onRoute();
	}

	// ERPNext adds the one item found whenever Enter is pressed while the search
	// box has text, wherever the cursor is. Confirming a discount with Enter
	// then puts another unit in the cart. Only let Enter through when the
	// cashier isn't in another field or a dialog.
	window.retail_pos?.on_bundle(() => {
		const proto = erpnext.PointOfSale.ItemSelector.prototype;
		const standard = proto.attach_shortcuts;

		proto.attach_shortcuts = function () {
			const selector = this;
			const keys = frappe.ui.keys;
			const on = keys.on;
			keys.on = function (key, handler) {
				if (key !== "enter") return on.apply(keys, arguments);
				return on.call(keys, key, function (e) {
					const target = e?.target;
					const search = selector.search_field?.$input?.[0];
					if (
						target &&
						target !== search &&
						target.closest?.("input, textarea, select, [contenteditable=true], .modal")
					) {
						return;
					}
					return handler.apply(this, arguments);
				});
			};
			try {
				return standard.apply(this, arguments);
			} finally {
				keys.on = on;
			}
		};
	});

	// ERPNext shows the HTML code of item descriptions in the cart, and saves its
	// shortened text on the invoice. Give both panels a copy with plain text.
	const plainText = (html) => {
		if (!/<[a-z!/]|&[a-z#0-9]+;/i.test(html || "")) return html;
		const spaced = html.replace(/<(br|\/(p|div|li|h[1-6]|tr|td))\b[^>]*>/gi, " $&");
		const page = new DOMParser().parseFromString(spaced, "text/html");
		page.querySelectorAll("script, style").forEach((node) => node.remove());
		return page.body.textContent.replace(/\s+/g, " ").trim();
	};
	window.retail_pos?.on_bundle(() => {
		const cart = erpnext.PointOfSale.ItemCart.prototype;
		const cartItem = cart.render_cart_item;
		cart.render_cart_item = function (item, ...rest) {
			return cartItem.call(this, { ...item, description: plainText(item.description) }, ...rest);
		};

		const details = erpnext.PointOfSale.ItemDetails.prototype;
		const detailsDom = details.render_dom;
		details.render_dom = function (item) {
			const text = frappe.utils.escape_html(plainText(item.description) || "");
			return detailsDom.call(this, { ...item, description: text });
		};
	});

	// Right after a sale, some ERPNext 16 versions hide the order panel when Recent
	// Orders opens, so the chosen order stays blank and can't be returned. End up
	// where newer versions do. With a draft open, ERPNext already gets it right.
	window.retail_pos?.on_bundle(() => {
		const proto = erpnext.PointOfSale.Controller.prototype;
		const standard = proto.toggle_recent_order_list;
		proto.toggle_recent_order_list = function (show) {
			const result = standard.apply(this, arguments);
			if (this.frm?.doc.docstatus === 1) {
				this.toggle_components(false);
				this.order_summary.toggle_component(true);
				if (!show) this.order_summary.load_summary_of(this.frm.doc, true);
			}
			return result;
		};
	});

	// Capture-phase so we see ERPNext's own input/clear (set_search_value
	// triggers "input") and reveal or hide results immediately.
	document.addEventListener(
		"input",
		(e) => {
			const t = e.target;
			if (t && t.closest && t.closest(".items-selector .search-field")) {
				applySearchResultsVisibility();
			}
		},
		true
	);

	if (typeof frappe !== "undefined") {
		$(document).on("page-change", onRoute);
		if (frappe.router && frappe.router.on) {
			frappe.router.on("change", onRoute);
		}
	} else {
		window.addEventListener("hashchange", onRoute);
		window.addEventListener("popstate", onRoute);
	}
})();
