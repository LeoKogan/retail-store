frappe.ui.form.on("Store Outlets", {
	setup(frm) {
		frm.set_query("warehouse", () => ({ filters: { is_group: 0, disabled: 0 } }));
	},
});
