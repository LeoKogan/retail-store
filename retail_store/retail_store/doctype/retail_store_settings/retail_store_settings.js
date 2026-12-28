frappe.ui.form.on("Retail Store Settings", {
	setup(frm) {
		frm.set_query("outlet_warehouse_group", () => ({ filters: { is_group: 1 } }));
	},
});
