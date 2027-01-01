// Escape Webshop search dropdown fields. The upstream ProductSearch builds
// recent-search chips and result rows with unescaped HTML, so a query such as
// <script>alert(1)</script> runs in the shopper's browser.
(function () {
	function esc(value) {
		if (window.frappe && frappe.utils && frappe.utils.escape_html) {
			return frappe.utils.escape_html(value == null ? "" : String(value));
		}
		return String(value == null ? "" : value)
			.replace(/&/g, "&amp;")
			.replace(/</g, "&lt;")
			.replace(/>/g, "&gt;")
			.replace(/"/g, "&quot;")
			.replace(/'/g, "&#39;");
	}

	function safeRoute(route) {
		route = String(route || "").replace(/^\/+/, "");
		if (!route || /[:<>"']/.test(route) || route.indexOf("javascript") === 0) return "#";
		return "/" + route.split("/").map(encodeURIComponent).join("/");
	}

	function safeThumb(url) {
		url = String(url || "");
		if (!url || /^(javascript|data):/i.test(url)) {
			return "/assets/webshop/images/cart-empty-state.png";
		}
		if (url.charAt(0) !== "/" && !/^https?:\/\//i.test(url)) {
			return "/assets/webshop/images/cart-empty-state.png";
		}
		return encodeURI(url);
	}

	function patchSearch() {
		var Search = window.webshop && webshop.ProductSearch;
		if (!Search || !Search.prototype || Search.prototype.__rsEscaped) return !!Search;
		Search.prototype.__rsEscaped = true;

		Search.prototype.populateRecentSearches = function () {
			var recents = this.getRecentSearches() || [];
			if (!recents.length) {
				this.recents_container.empty().append(
					$("<span>").addClass("text-muted").text(__("No searches yet."))
				);
				return;
			}
			var box = this.recents_container.empty();
			recents.forEach(function (key) {
				var chip = $(
					'<div class="recent-search mr-1" style="font-size: 13px">' +
						'<span class="mr-2">' +
						'<svg width="20" height="20" viewBox="0 0 16 16" fill="none" xmlns="http://www.w3.org/2000/svg">' +
						'<path d="M8 14C11.3137 14 14 11.3137 14 8C14 4.68629 11.3137 2 8 2C4.68629 2 2 4.68629 2 8C2 11.3137 4.68629 14 8 14Z" stroke="var(--gray-500)" stroke-miterlimit="10" stroke-linecap="round" stroke-linejoin="round"/>' +
						'<path d="M8.00027 5.20947V8.00017L10 10" stroke="var(--gray-500)" stroke-miterlimit="10" stroke-linecap="round" stroke-linejoin="round"/>' +
						"</svg></span></div>"
				);
				chip.append(document.createTextNode(String(key)));
				box.append(chip);
			});
			this.attachEventListenersToChips();
		};

		Search.prototype.populateResults = function (product_results) {
			var box = this.products_container.empty();
			var query = (this.searchBox && this.searchBox.val()) || "";
			if (!product_results || !product_results.length) {
				if (query && query.length >= 3) {
					box.append($("<div>").addClass("dropdown-item text-muted rs-no-products").text(__("No products found")));
				}
				return;
			}
			product_results.forEach(function (res) {
				var row = $('<div class="dropdown-item" style="display: flex;"></div>');
				row.append($("<img>").addClass("item-thumb col-2").attr("src", safeThumb(res.thumbnail)));
				var body = $('<div class="col-9" style="white-space: normal;"></div>');
				body.append($("<a>").attr("href", safeRoute(res.route)).text(res.web_item_name || res.item_name || ""));
				body.append("<br>");
				body.append($("<span>").addClass("brand-line").text(res.brand ? "by " + res.brand : ""));
				row.append(body);
				box.append(row);
			});
		};

		Search.prototype.populateCategoriesList = function (category_results) {
			if (!this.category_container) return;
			var box = this.category_container.empty();
			if (!category_results || !category_results.length) return;
			box.append($("<div>").addClass("mb-2").append($("<b>").text(__("Categories"))));
			category_results.forEach(function (category) {
				box.append(
					$("<a>")
						.attr("href", safeRoute(category.route))
						.addClass("btn btn-sm category-chip mr-2 mb-2")
						.attr("role", "button")
						.css("font-size", "13px")
						.text(category.name || "")
				);
			});
		};

		return true;
	}

	function start() {
		if (patchSearch()) return;
		var tries = 0;
		var timer = setInterval(function () {
			if (patchSearch() || ++tries > 40) clearInterval(timer);
		}, 250);
	}

	if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
	else start();
})();
