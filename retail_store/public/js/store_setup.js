// Asks for the stores after Retail Store is installed (server side: retail_store/store_setup.py).
frappe.provide("retail_store");

const RETAIL_STORE_SETUP_LATER = "retail_store_setup_later";

retail_store.set_up_stores = async function ({ automatic = false } = {}) {
	const { message: setup } = await frappe.call("retail_store.store_setup.get_store_setup");
	if (!setup || (automatic && !setup.needs_stores)) return;

	const esc = frappe.utils.escape_html;
	const intro = setup.stores.length
		? __("These warehouses are already in {0}. Fill in their addresses, remove any that isn't a store, and add the stores that are missing.", [esc(setup.group)])
		: __("Add each of your stores. Each one gets its own warehouse, so stock is counted per store.");

	const dialog = new frappe.ui.Dialog({
		title: __("Set Up Your Stores"),
		size: "extra-large",
		fields: [
			{ fieldname: "intro", fieldtype: "HTML", options: `<p class="text-muted">${intro}</p>` },
			{
				fieldname: "company",
				fieldtype: "Link",
				options: "Company",
				label: __("Company"),
				hidden: setup.group ? 1 : 0,
				reqd: setup.group ? 0 : 1,
				default: setup.companies.length === 1 ? setup.companies[0] : undefined,
			},
			{
				fieldname: "stores",
				fieldtype: "Table",
				label: __("Stores"),
				in_place_edit: true,
				data: setup.stores.length ? setup.stores : [{}],
				fields: [
					{ fieldname: "store_name", fieldtype: "Data", label: __("Store Name"), in_list_view: 1, reqd: 1, columns: 2 },
					{ fieldname: "address_line1", fieldtype: "Data", label: __("Street Address"), in_list_view: 1, reqd: 1, columns: 3 },
					{ fieldname: "city", fieldtype: "Data", label: __("City"), in_list_view: 1, reqd: 1, columns: 2 },
					{ fieldname: "state", fieldtype: "Data", label: __("State/Province"), in_list_view: 1, columns: 1 },
					{
						fieldname: "warehouse",
						fieldtype: "Link",
						options: "Warehouse",
						label: __("Warehouse"),
						in_list_view: 1,
						columns: 2,
						placeholder: __("New"),
						only_select: 1,
						get_query: () => ({
							filters: [
								["Warehouse", "is_group", "=", 0],
								["Warehouse", "disabled", "=", 0],
								...(setup.group ? [["Warehouse", "name", "descendants of", setup.group]] : []),
							],
						}),
					},
				],
			},
			{
				fieldname: "help",
				fieldtype: "HTML",
				options: `<p class="text-muted small">${__(
					"Leave Warehouse empty to create one with the store's name. You can add hours, goals and duties to each store later."
				)}</p>`,
			},
		],
		primary_action_label: __("Create Stores"),
		async primary_action({ company }) {
			const stores = dialog.fields_dict.stores.grid
				.get_data()
				.map(({ store_name, address_line1, city, state, warehouse }) => ({
					store_name,
					address_line1,
					city,
					state,
					warehouse,
				}))
				.filter((row) => Object.values(row).some(Boolean));
			const { message: created } = await frappe.call({
				method: "retail_store.store_setup.create_stores",
				type: "POST",
				args: { stores, company },
				freeze: true,
				freeze_message: __("Creating your stores"),
			});
			if (!created) return;
			frappe.boot.retail_store_needs_stores = false;
			dialog.hide();
			frappe.show_alert({ message: __("Stores created: {0}", [created.map(esc).join(", ")]), indicator: "green" });
			frappe.set_route("List", "Store Outlets");
			if (cur_list?.doctype === "Store Outlets") cur_list.refresh();
		},
	});

	if (automatic) {
		dialog.set_secondary_action_label(__("Not Now"));
		dialog.set_secondary_action(() => dialog.hide());
		// Ask again in the next browser session, not on every page load.
		dialog.on_hide = () => sessionStorage.setItem(RETAIL_STORE_SETUP_LATER, "1");
	}
	dialog.show();
};

$(document).on("app_ready", () => {
	if (!frappe.boot.retail_store_needs_stores || sessionStorage.getItem(RETAIL_STORE_SETUP_LATER)) return;
	retail_store.set_up_stores({ automatic: true });
});
