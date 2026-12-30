// Store credit on the Customer form: the balance, its history, and adding credit.
frappe.ui.form.on("Customer", {
	async refresh(frm) {
		if (frm.is_new() || !frappe.model.can_read("Store Credit Entry")) return;
		const customer = frm.doc.name;
		const { message: rows } = await frappe.call({
			method: "retail_store.store_credit.get_customer_credit",
			type: "GET",
			args: { customer },
		});
		// The form can show another customer by the time the answer arrives.
		if (!rows || !rows.length || frm.doc.name !== customer) return;

		// The menu is on every tab, so its name carries the balance.
		const held = rows.filter((row) => row.balance);
		const amounts = (held.length ? held : rows.slice(0, 1)).map((row) => format_currency(row.balance, row.currency));
		const group = __("Store Credit: {0}", [amounts.join(" + ")]);
		frm.add_custom_button(
			__("View History"),
			() => frappe.set_route("List", "Store Credit Entry", { customer }),
			group
		);
		if (frappe.model.can_create("Store Credit Entry")) {
			frm.add_custom_button(
				__("Add or Remove Credit"),
				() => frappe.new_doc("Store Credit Entry", { customer }),
				group
			);
		}
	},
});
