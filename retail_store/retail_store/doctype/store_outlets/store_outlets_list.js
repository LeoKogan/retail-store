frappe.listview_settings["Store Outlets"] = {
	onload(listview) {
		if (!frappe.user.has_role("System Manager")) return;
		listview.page.add_inner_button(__("Set Up Stores"), () => retail_store.set_up_stores());
	},
};
