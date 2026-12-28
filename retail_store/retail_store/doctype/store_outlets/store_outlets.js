frappe.ui.form.on("Store Outlets", {
	setup(frm) {
		frm.set_query("warehouse", () => {
			const filters = [
				["Warehouse", "is_group", "=", 0],
				["Warehouse", "disabled", "=", 0],
			];
			if (frm.outlet_warehouse_group) {
				filters.push(["Warehouse", "name", "descendants of", frm.outlet_warehouse_group]);
			}
			return { filters };
		});
	},

	async refresh(frm) {
		// Only people who can change the warehouse need the group, and only they can read the setting.
		if (!frm.fields_dict.warehouse || !frappe.perm.has_perm("Store Outlets", 1, "write")) return;
		frm.outlet_warehouse_group = await frappe.db.get_single_value(
			"Retail Store Settings",
			"outlet_warehouse_group"
		);
	},
});
