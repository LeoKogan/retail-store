// Category listing extras: filters, sorting, product count, and a no-results line.
(function () {
	function params() {
		return new URLSearchParams(window.location.search);
	}

	function setParam(key, value) {
		var q = params();
		if (value) q.set(key, value);
		else q.delete(key);
		q.delete("start");
		var next = window.location.pathname + (q.toString() ? "?" + q.toString() : "");
		window.location.href = next;
	}

	function ensureToolbar() {
		var listing = document.getElementById("product-listing");
		if (!listing || listing.querySelector(".rs-listing-tools")) return;
		var q = params();
		var bar = document.createElement("div");
		bar.className = "rs-listing-tools d-flex flex-wrap align-items-center mb-3";
		bar.innerHTML =
			'<label class="mr-2 mb-0">Sort <select class="form-control form-control-sm d-inline-block rs-sort" style="width:auto">' +
			'<option value="">Featured</option>' +
			'<option value="name">Name</option>' +
			'<option value="price">Price: low to high</option>' +
			'<option value="price_desc">Price: high to low</option>' +
			'<option value="newest">Newest</option>' +
			"</select></label>" +
			'<span class="rs-product-count text-muted ml-auto"></span>';
		listing.insertBefore(bar, listing.firstChild);
		bar.querySelector(".rs-sort").value = q.get("sort") || "";
		bar.querySelector(".rs-sort").addEventListener("change", function (e) {
			setParam("sort", e.target.value);
		});
	}

	function webshopFiltersPresent(panel) {
		if (!panel) return false;
		return !!panel.querySelector(".product-filter, .field-filter, .attribute-filter, .filter-block, .filter-lookup-input");
	}

	function fitListingWidth() {
		var listing = document.getElementById("product-listing");
		var panel = document.getElementById("product-filters");
		if (!listing) return;
		var column = panel ? panel.closest(".col-md-3, .col-12") : null;
		if (webshopFiltersPresent(panel)) {
			document.body.classList.remove("rs-listing-full");
			if (column) column.hidden = false;
			listing.classList.remove("col-md-12");
			if (!listing.classList.contains("col-md-9")) listing.classList.add("col-md-9");
			return;
		}
		document.body.classList.add("rs-listing-full");
		if (column) column.hidden = true;
		listing.classList.remove("col-md-9");
		listing.classList.add("col-md-12");
	}

	function ensureFilters() {
		var panel = document.getElementById("product-filters");
		fitListingWidth();
		if (!panel || panel.querySelector(".rs-shop-filters")) return;
		if (!webshopFiltersPresent(panel) && !document.body.classList.contains("rs-listing-full")) return;
		if (document.body.classList.contains("rs-listing-full")) {
			// Keep price and stock controls with the listing when the empty sidebar is gone.
			var listing = document.getElementById("product-listing");
			if (!listing || listing.querySelector(".rs-shop-filters")) return;
			panel = listing;
		}
		var q = params();
		var box = document.createElement("div");
		box.className = "rs-shop-filters mb-4";
		box.innerHTML =
			'<div class="filter-label mb-2">Price</div>' +
			'<div class="d-flex mb-3"><input type="number" min="0" class="form-control form-control-sm rs-min-price mr-1" placeholder="Min">' +
			'<input type="number" min="0" class="form-control form-control-sm rs-max-price" placeholder="Max"></div>' +
			'<label class="d-block mb-3"><input type="checkbox" class="rs-in-stock"> In stock</label>' +
			'<button type="button" class="btn btn-default btn-sm rs-apply-filters">Apply</button>';
		panel.appendChild(box);
		fitListingWidth();
		box.querySelector(".rs-min-price").value = q.get("min_price") || "";
		box.querySelector(".rs-max-price").value = q.get("max_price") || "";
		box.querySelector(".rs-in-stock").checked = q.get("in_stock") === "1";
		box.querySelector(".rs-apply-filters").addEventListener("click", function () {
			var next = params();
			var min = box.querySelector(".rs-min-price").value;
			var max = box.querySelector(".rs-max-price").value;
			if (min) next.set("min_price", min); else next.delete("min_price");
			if (max) next.set("max_price", max); else next.delete("max_price");
			if (box.querySelector(".rs-in-stock").checked) next.set("in_stock", "1"); else next.delete("in_stock");
			next.delete("start");
			window.location.href = window.location.pathname + (next.toString() ? "?" + next.toString() : "");
		});
	}

	function patchFilterCall() {
		if (!window.frappe || !frappe.call || frappe.call.__rsListing) return;
		var original = frappe.call;
		var wrapped = function (opts) {
			if (opts && typeof opts === "object") {
				var method = opts.method;
				if (!method && typeof opts.url === "string") {
					var m = opts.url.match(/\/api\/method\/([^?]+)/);
					if (m) method = decodeURIComponent(m[1]);
				}
				if (method === "webshop.webshop.api.get_product_filter_data" || method === "retail_store.webshop.cart.get_product_filter_data") {
					opts.args = opts.args || {};
					var args = opts.args.query_args;
					if (typeof args === "string") {
						try { args = JSON.parse(args); } catch (e) { args = {}; }
					}
					args = args || {};
					var q = params();
					["sort", "min_price", "max_price", "in_stock"].forEach(function (key) {
						if (q.get(key)) args[key] = q.get(key);
					});
					opts.args.query_args = args;
					var done = opts.callback;
					opts.callback = function (r) {
						if (done) done(r);
						var count = r && r.message && r.message.items_count;
						var el = document.querySelector(".rs-product-count");
						if (el && count != null) el.textContent = count + (count === 1 ? " product" : " products");
						if (r && r.message && (!r.message.items || !r.message.items.length)) {
							var listing = document.getElementById("product-listing");
							if (listing && !listing.querySelector(".rs-no-products") && !listing.querySelector(".cart-empty")) {
								var empty = document.createElement("div");
								empty.className = "rs-no-products alert alert-light mt-3";
								empty.textContent = "No products found";
								listing.appendChild(empty);
							}
						}
					};
				}
			}
			return original.apply(this, arguments);
		};
		for (var k in original) wrapped[k] = original[k];
		wrapped.__rsListing = true;
		if (frappe.call.__rsShop) wrapped.__rsShop = true;
		frappe.call = wrapped;
	}

	function start() {
		if (!document.getElementById("product-listing") && !document.getElementById("product-filters")) return;
		ensureToolbar();
		ensureFilters();
		fitListingWidth();
		patchFilterCall();
	}

	if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
	else start();
	var tries = 0;
	var timer = setInterval(function () {
		start();
		if (++tries > 20) clearInterval(timer);
	}, 250);
})();
