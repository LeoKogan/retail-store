(function () {
	var timer = null;
	var sequence = 0;

	function label(tag, text) {
		var el = document.createElement(tag);
		el.textContent = text == null ? "" : String(text);
		return el;
	}

	window.rsInitShipping = function (api) {
		var page = document.getElementById("rs-checkout-page");
		var shipFields = document.getElementById("rs-shipping-fields");
		var box = document.getElementById("rs-shipping-options");
		var sameBox = document.getElementById("rs-billing-same");
		if (!page || !shipFields || !box || !sameBox) return;

		function render(methods) {
			var current = api.shippingMethod();
			if (current === "shipping") {
				var cheapest = (methods || []).find(function (m) { return m.cheapest && m.available; });
				if (cheapest) current = cheapest.id;
			}
			var wasShipping = shipFields.style.display !== "none";
			box.textContent = "";
			(methods || []).forEach(function (m) {
				var row = document.createElement("label");
				row.className = "d-block";
				var input = document.createElement("input");
				input.type = "radio";
				input.name = "rs-shipping";
				input.value = m.id;
				// Keep the chosen delivery method selected while an address is edited,
				// so the shopper can correct the postal code. The server rejects
				// an order whose shipping method is unavailable.
				input.disabled = !m.available && !m.pending && m.id !== current;
				input.checked = m.id === current;
				row.appendChild(input);
				row.appendChild(document.createTextNode(" " + (m.label || "")));
				if (m.id !== "pickup" && m.available && m.formatted_amount) {
					row.appendChild(document.createTextNode(" "));
					row.appendChild(label("span", m.formatted_amount));
				}
				if (m.note) {
					row.appendChild(document.createTextNode(" "));
					var note = label("span", "(" + m.note + ")");
					note.className = "text-muted small";
					row.appendChild(note);
				}
				box.appendChild(row);
			});
			if (!box.querySelector("input[name=rs-shipping]:checked")) {
				var fallback = null;
				if (current && current !== "pickup") {
					// The chosen option is gone for this address: use the cheapest available shipping option.
					var candidates = Array.prototype.filter.call(box.querySelectorAll("input[name=rs-shipping]"), function (el) {
						return el.value !== "pickup" && !el.disabled;
					});
					fallback = candidates.length ? candidates[0] : null;
				}
				if (!fallback) fallback = box.querySelector("input[name=rs-shipping][value=pickup]");
				if (fallback) fallback.checked = true;
			}
			if (!wasShipping || api.shippingMethod() === "pickup") api.toggleShippingFields();
		}

		function refresh() {
			clearTimeout(timer);
			var id = ++sequence;
			var method = api.shippingMethod();
			frappe.call({
				method: "retail_store.webshop.checkout.quote",
				args: {
					shipping_method: method,
					province: api.val("rs-ship-province"),
					postal_code: api.val("rs-ship-postal"),
					country: api.val("rs-ship-country") || "Canada"
				},
				callback: function (r) {
					if (id !== sequence || !r.message) return;
					render(r.message.shipping_methods);
					if (api.shippingMethod() !== method) {
						// The selection changed while rendering (for example the chosen option
						// is not offered for the new postal code): price the option now selected.
						refresh();
						return;
					}
					var c = r.message.cart;
					var mismatch = document.getElementById("rs-ship-province-error");
					if (!mismatch) {
						mismatch = document.createElement("div");
						mismatch.id = "rs-ship-province-error";
						mismatch.className = "text-danger small mt-2 mb-2";
						mismatch.setAttribute("role", "alert");
						shipFields.appendChild(mismatch);
					}
					mismatch.textContent = r.message.address_error || "";
					var ship = (r.message.shipping_methods || []).find(function (m) { return m.id === api.shippingMethod(); });
					document.getElementById("rs-sum-subtotal").textContent = c.formatted_subtotal;
					document.getElementById("rs-sum-shipping").textContent =
						ship && ship.id !== "pickup" && !ship.available ? "—" : c.formatted_shipping;
					document.getElementById("rs-sum-gst").textContent = c.formatted_gst;
					var gstLabel = document.getElementById("rs-sum-gst-label");
					if (gstLabel) gstLabel.textContent = (c.tax_label || "GST") + " (" + Number(c.gst_rate || 0) + "%)";
					document.getElementById("rs-sum-total").textContent = c.formatted_total;
				}
			});
		}
		window.rsRefreshShipping = refresh;

		box.addEventListener("change", function () {
			if (api.shippingMethod() !== "pickup" && shipFields.style.display === "none") {
				sameBox.checked = true;
			}
		}, true);

		document.getElementById("rs-ship-postal").addEventListener("input", function () {
			clearTimeout(timer);
			timer = setTimeout(refresh, 250);
		});

		page.addEventListener("click", function (e) {
			if (!e.target || e.target.id !== "rs-pay") return;
			if (api.shippingMethod() === "pickup") return;
			var us = api.val("rs-ship-country") === "United States";
			var code = us ? api.val("rs-ship-postal") : api.val("rs-ship-postal").replace(/\s/g, "");
			var valid = us
				? /^[0-9]{5}(-[0-9]{4})?$/.test(code)
				: /^[ABCEGHJ-NPRSTVXY][0-9][ABCEGHJ-NPRSTV-Z][0-9][ABCEGHJ-NPRSTV-Z][0-9]$/i.test(code);
			if (!valid) {
				e.preventDefault();
				e.stopImmediatePropagation();
				var error = document.getElementById("rs-checkout-error");
				error.textContent = us ? "Enter a valid US ZIP code, like 98101 or 98101-1234." : "Enter a valid Canadian postal code, like T2P 1J9.";
				error.style.display = "";
				error.scrollIntoView({ behavior: "smooth", block: "center" });
			}
		}, true);
	};
})();
