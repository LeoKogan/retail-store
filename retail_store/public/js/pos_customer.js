/**
 * "+ New customer" next to the POS customer search: name, phone and email
 * only. Group and territory are filled in on the server
 * (retail_store/pos/customer.py). If the phone or email already belongs to a
 * customer, the cashier is offered that customer instead of a duplicate.
 * The new or found customer is put on the sale straight away.
 *
 * Patches erpnext.PointOfSale.ItemCart.prototype.make_customer_selector,
 * which ERPNext calls whenever the customer box is (re)drawn.
 */
(() => {
	const METHOD = "retail_store.pos.customer.quick_create_customer";
	const esc = (v) => frappe.utils.escape_html(v == null ? "" : String(v));

	function pick_customer(cart, name) {
		// Same path as choosing from the search list: ERPNext's onchange
		// sets the invoice customer and redraws the section.
		cart.customer_field.set_value(name);
	}

	function quick_customer_dialog(cart, typed) {
		const looks_like_phone = /^[\d\s()+.-]{7,}$/.test(typed || "");
		const looks_like_email = /@/.test(typed || "");
		const pos_profile = cart.events.get_frm()?.doc?.pos_profile;

		const d = new frappe.ui.Dialog({
			title: __("New Customer"),
			fields: [
				{
					fieldtype: "Data",
					fieldname: "customer_name",
					label: __("Name"),
					reqd: 1,
					default: looks_like_phone || looks_like_email ? "" : typed,
				},
				{
					fieldtype: "Data",
					fieldname: "mobile_no",
					label: __("Phone"),
					options: "Phone",
					default: looks_like_phone ? typed : "",
				},
				{
					fieldtype: "Data",
					fieldname: "email_id",
					label: __("Email"),
					options: "Email",
					default: looks_like_email ? typed : "",
				},
			],
			primary_action_label: __("Add to Sale"),
			primary_action: (values) => save(values, 0),
		});
		d.$wrapper.addClass("retail-quick-customer");

		async function save(values, allow_duplicate) {
			const r = await frappe.call({
				method: METHOD,
				args: { ...values, pos_profile, allow_duplicate },
				freeze: true,
			});
			const m = r.message || {};
			if (m.customer) {
				d.hide();
				pick_customer(cart, m.customer);
				frappe.show_alert({
					message: __("Customer {0} added", [esc(m.customer_name)]),
					indicator: "green",
				});
				return;
			}
			if (m.existing) {
				const on = m.matched_on === "email" ? __("email") : __("phone number");
				frappe.confirm(
					__("{0} already has this {1}. Use {0} for this sale?", [
						`<b>${esc(m.existing_name)}</b>`,
						on,
					]),
					() => {
						d.hide();
						pick_customer(cart, m.existing);
					},
					() => {
						// Cashier says it is a different person: create anyway.
						frappe.confirm(__("Create a new customer anyway?"), () => save(values, 1));
					}
				);
			}
		}

		d.show();
		setTimeout(() => {
			const first = d.get_value("customer_name") ? "mobile_no" : "customer_name";
			d.fields_dict[first].$input?.trigger("focus");
		}, 250);
	}

	retail_pos.on_bundle(() => {
		const proto = erpnext.PointOfSale.ItemCart.prototype;
		const standard = proto.make_customer_selector;

		proto.make_customer_selector = function () {
			standard.apply(this, arguments);
			if (!frappe.model.can_create("Customer")) return;
			const cart = this;
			const $btn = $(`
				<button type="button" class="btn btn-default btn-sm retail-new-customer-btn">
					+ ${__("New customer")}
				</button>`);
			this.$customer_section.find(".customer-field").addClass("retail-has-new-btn").after($btn);
			$btn.on("click", () => {
				const typed = (cart.customer_field?.get_input_value?.() || "").trim();
				quick_customer_dialog(cart, typed);
			});
		};
	});
})();
