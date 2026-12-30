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
		offer_register(frm);

		// Always one row for each month: the server adds them.
		frm.set_df_property("lights_on_goals", "cannot_add_rows", true);
		frm.set_df_property("lights_on_goals", "cannot_delete_rows", true);

		// Only people who can change the warehouse need the group, and only they can read the setting.
		if (!frm.fields_dict.warehouse || !frappe.perm.has_perm("Store Outlets", 1, "write")) return;
		frm.outlet_warehouse_group = await frappe.db.get_single_value(
			"Retail Store Settings",
			"outlet_warehouse_group"
		);
	},
});

// A store without a register can't sell. Set Up Stores makes one, with its accounts.
async function offer_register(frm) {
	const { name, warehouse, status } = frm.doc;
	if (frm.is_new() || !warehouse || status === "Closed" || !frappe.user.has_role("System Manager")) return;
	const registers = await frappe.db.count("POS Profile", { filters: { warehouse, disabled: 0 } });
	if (registers || frm.doc.name !== name) return;
	frm.add_custom_button(__("Create Register"), () => retail_store.set_up_stores());
}
