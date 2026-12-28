/**
 * Runs Retail POS extensions once ERPNext's POS classes exist.
 *
 * ERPNext loads its POS classes (erpnext.PointOfSale.Controller, ItemCart,
 * ...) from point-of-sale.bundle.js inside the page's on_page_load, and the
 * Controller starts the opening check straight away. To change how the
 * register opens we must patch the classes before that, so this wraps
 * on_page_load: load the bundle, run every registered patch once, then hand
 * over to ERPNext's own on_page_load (its frappe.require of the same bundle
 * then returns at once from cache).
 *
 * Other files register with: retail_pos.on_bundle(() => { ...patch... });
 *
 * Listed first in hooks.py page_js for "point-of-sale".
 */
(() => {
	window.retail_pos = window.retail_pos || { patches: [], patched: false };
	const rp = window.retail_pos;

	rp.on_bundle = rp.on_bundle || function (fn) {
		if (rp.patched) {
			fn();
		} else {
			rp.patches.push(fn);
		}
	};

	rp.run_patches = function () {
		if (rp.patched) return;
		rp.patched = true;
		rp.patches.forEach((fn) => {
			try {
				fn();
			} catch (e) {
				// One broken patch must not stop the POS from opening.
				console.error("retail POS patch failed", e);
			}
		});
	};

	const page = frappe.pages && frappe.pages["point-of-sale"];
	if (!page || page.__retail_wrapped) return;

	const original = page.on_page_load;
	if (typeof original !== "function") return;
	page.__retail_wrapped = true;

	page.on_page_load = function (wrapper) {
		const self = this;
		frappe.require("point-of-sale.bundle.js", () => {
			rp.run_patches();
			original.call(self, wrapper);
		});
	};
})();
