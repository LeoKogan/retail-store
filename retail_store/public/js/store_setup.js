// Asks for the stores after Retail Store is installed (server side: retail_store/store_setup.py
// and retail_store/register_setup.py).
frappe.provide("retail_store");

const RETAIL_STORE_SETUP_LATER = "retail_store_setup_later";

retail_store.set_up_stores = async function ({ automatic = false } = {}) {
	const { message: setup } = await frappe.call("retail_store.store_setup.get_store_setup");
	if (!setup || (automatic && !setup.needs_stores)) return;

	const esc = frappe.utils.escape_html;
	const names = (list) => list.map(esc).join(", ");
	const note = (text, css = "text-muted") => `<p class="${css}">${text}</p>`;
	const intro = setup.stores.length
		? __("These warehouses are already in {0}. Fill in their addresses, remove any that isn't a store, and add the stores that are missing.", [esc(setup.group)])
		: setup.needs_stores
			? __("Add each of your stores. Each one gets its own warehouse, so stock is counted per store.")
			: __("Add any store that's missing, or leave the list empty to only create registers for the stores you have.");
	const company = setup.company || (setup.companies.length === 1 ? setup.companies[0] : undefined);
	const get_company = () => setup.company || dialog.get_value("company");

	const dialog = new frappe.ui.Dialog({
		title: __("Set Up Your Stores"),
		size: "extra-large",
		fields: [
			{ fieldname: "intro", fieldtype: "HTML", options: note(intro) },
			{
				fieldname: "company",
				fieldtype: "Link",
				options: "Company",
				label: __("Company"),
				hidden: setup.group ? 1 : 0,
				reqd: setup.group ? 0 : 1,
				default: company,
				onchange: () => load_registers(),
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
				options: note(
					__("Leave Warehouse empty to create one with the store's name. You can add hours, goals and duties to each store later."),
					"text-muted small"
				),
			},
			{ fieldname: "register_section", fieldtype: "Section Break", label: __("Registers") },
			{ fieldname: "register_problems", fieldtype: "HTML" },
			{
				fieldname: "create_registers",
				fieldtype: "Check",
				label: __("Create a register (POS Profile) for each store"),
				description: __("A store whose warehouse already has a register keeps it."),
			},
			{
				fieldname: "existing_stores",
				fieldtype: "Check",
				hidden: 1,
				depends_on: "eval:doc.create_registers",
			},
			{ fieldname: "register_notes", fieldtype: "HTML", depends_on: "eval:doc.create_registers" },
			{
				fieldname: "separate_cash",
				fieldtype: "Check",
				default: 1,
				depends_on: "eval:doc.create_registers",
				label: __("Keep each store's cash in its own account"),
				description: __("Each store gets its own cash payment method and account. Without this, all stores share one."),
			},
			{
				fieldname: "payments",
				fieldtype: "Table",
				label: __("Other Payment Methods, Shared by All Stores"),
				in_place_edit: true,
				depends_on: "eval:doc.create_registers",
				data: [],
				fields: [
					{
						fieldname: "mode_of_payment",
						fieldtype: "Link",
						options: "Mode of Payment",
						label: __("Payment Method"),
						in_list_view: 1,
						reqd: 1,
						columns: 4,
						get_query: () => ({ filters: { enabled: 1 } }),
					},
					{
						fieldname: "account",
						fieldtype: "Link",
						options: "Account",
						label: __("Account"),
						placeholder: __("New"),
						in_list_view: 1,
						columns: 6,
						get_query: () => ({
							filters: {
								company: get_company(),
								is_group: 0,
								disabled: 0,
								account_type: ["in", ["Cash", "Bank", "Receivable"]],
							},
						}),
					},
				],
			},
			{ fieldname: "payment_notes", fieldtype: "HTML", depends_on: "eval:doc.create_registers" },
			{
				fieldname: "taxes_and_charges",
				fieldtype: "Link",
				options: "Sales Taxes and Charges Template",
				label: __("Sales Taxes"),
				depends_on: "eval:doc.create_registers",
				get_query: () => ({ filters: { company: get_company(), disabled: 0 } }),
			},
			{ fieldname: "register_column", fieldtype: "Column Break" },
			{
				fieldname: "selling_price_list",
				fieldtype: "Link",
				options: "Price List",
				label: __("Price List"),
				depends_on: "eval:doc.create_registers",
				get_query: () => ({ filters: { selling: 1, enabled: 1 } }),
			},
			{
				fieldname: "stop_rounding",
				fieldtype: "Check",
				hidden: 1,
				depends_on: "eval:doc.create_registers",
				label: __("Don't round totals to a whole amount"),
				description: __("Without this, a sale of 10.45 is charged as 10. It changes Global Defaults, so it applies to every sales and purchase document."),
			},
		],
		primary_action_label: __("Create"),
		async primary_action(values) {
			const filled = (fieldname, columns) =>
				dialog.fields_dict[fieldname].grid
					.get_data()
					.map((row) => Object.fromEntries(columns.map((column) => [column, row[column]])))
					.filter((row) => Object.values(row).some(Boolean));
			const registers = values.create_registers
				? {
						separate_cash: values.separate_cash,
						payments: filled("payments", ["mode_of_payment", "account"]),
						taxes_and_charges: values.taxes_and_charges,
						selling_price_list: values.selling_price_list,
						stop_rounding: values.stop_rounding,
						existing_stores: values.existing_stores,
				  }
				: null;
			const args = {
				stores: filled("stores", ["store_name", "address_line1", "city", "state", "warehouse"]),
				company: get_company(),
				registers,
			};
			const run = async (preview, message) =>
				(
					await frappe.call({
						method: "retail_store.store_setup.create_stores",
						type: "POST",
						args: { ...args, preview },
						freeze: true,
						freeze_message: message,
					})
				).message;

			// Show everything that will be added, the accounts above all, before saving any of it.
			const plan = await run(1, __("Checking"));
			if (!plan || !(await confirm_plan(plan))) return;
			const created = await run(0, __("Creating your stores"));
			if (!created) return;
			frappe.boot.retail_store_needs_stores = false;
			dialog.hide();
			const done = [];
			if (created["Store Outlets"].length) done.push(__("Stores created: {0}", [names(created["Store Outlets"])]));
			if (created["POS Profile"]?.length) done.push(__("Registers created: {0}", [names(created["POS Profile"])]));
			frappe.show_alert({ message: done.join("<br>") || __("Nothing was missing"), indicator: "green" }, 10);
			frappe.set_route("List", "Store Outlets");
			if (cur_list?.doctype === "Store Outlets") cur_list.refresh();
		},
	});

	function confirm_plan(plan) {
		const lines = [
			[__("Stores"), plan["Store Outlets"]],
			[__("Warehouses"), plan["Warehouse"]],
			[__("Registers (POS Profiles)"), plan["POS Profile"]],
			[__("Accounts"), plan["Account"]],
			[__("Cost centers, for sales per store"), plan["Cost Center"]],
			[__("Payment methods"), plan["Mode of Payment"]],
			[__("Customer selected on every new sale"), plan["Customer"]],
		]
			.filter(([, list]) => list?.length)
			.map(([label, list]) => `<li><b>${label}</b>: ${names(list)}</li>`);
		const extra = [
			plan.kept.length ? note(__("Kept as they are: {0}", [names(plan.kept)])) : "",
			plan["POS Profile"]?.length && !dialog.get_value("taxes_and_charges")
				? note(__("No Sales Taxes are chosen, so these registers will not charge tax."), "text-danger")
				: "",
			plan["POS Profile"]?.length && !dialog.get_value("selling_price_list")
				? note(__("No Price List is chosen, so these registers may show no prices."), "text-danger")
				: "",
			plan.stops_rounding ? note(__("Totals will no longer be rounded to a whole amount, on every document.")) : "",
			note(__("Till cash accounts will be created if missing, and blank till cash account mappings will be filled. Existing mappings are kept.")),
		].join("");
		const body = lines.length
			? `<p>${__("This will be created:")}</p><ul>${lines.join("")}</ul>`
			: note(__("Nothing is missing, so nothing will be created."));
		return new Promise((resolve) => {
			const check = frappe.confirm(body + extra, () => resolve(true), () => resolve(false));
			check.set_title(__("Check Before Saving"));
		});
	}

	// Fill the register part for the company, and say what is missing.
	async function load_registers() {
		const for_company = get_company();
		if (for_company === dialog.registers_for) return;
		dialog.registers_for = for_company;
		const registers = for_company
			? (await frappe.call("retail_store.register_setup.get_register_setup", { company: for_company })).message
			: null;
		if (for_company !== dialog.registers_for) return;

		const possible = Boolean(registers && !registers.problems.length);
		dialog.set_df_property("create_registers", "read_only", possible ? 0 : 1);
		dialog.fields_dict.register_problems.html(
			registers?.problems.length
				? note(__("Registers can't be created yet, only stores.") + " " + names(registers.problems), "text-danger")
				: ""
		);

		const stores = registers?.stores || [];
		const no_warehouse = registers?.stores_without_warehouse || [];
		dialog.set_df_property("existing_stores", "hidden", stores.length ? 0 : 1);
		dialog.set_df_property(
			"existing_stores",
			"label",
			__("Also for the stores that have none yet: {0}", [names(stores)])
		);
		dialog.fields_dict.register_notes.html(
			no_warehouse.length
				? note(__("These stores need a warehouse before they can have a register: {0}", [names(no_warehouse)]), "text-danger")
				: ""
		);
		dialog.fields_dict.payment_notes.html(
			registers?.without_account.length
				? note(
						__("Leave Account empty to create one with the payment method's name. You can also add: {0}.", [names(registers.without_account)]),
						"text-muted small"
				  )
				: ""
		);

		dialog.fields_dict.payments.df.data = registers?.payments || [];
		dialog.fields_dict.payments.grid.refresh();
		// Say why a field is empty, so that nobody takes it for a value that failed to load.
		dialog.set_df_property(
			"taxes_and_charges",
			"description",
			registers && !registers.taxes_and_charges
				? __("No tax template is marked as Default for this company. Choose one, or no tax is charged.")
				: ""
		);
		dialog.set_df_property(
			"selling_price_list",
			"description",
			registers && !registers.selling_price_list
				? __("No single selling price list in the company's currency was found. Choose one.")
				: ""
		);
		dialog.set_df_property("stop_rounding", "hidden", registers?.rounds_sales ? 0 : 1);
		await dialog.set_values({
			taxes_and_charges: registers?.taxes_and_charges || "",
			selling_price_list: registers?.selling_price_list || "",
			stop_rounding: registers?.rounds_sales ? 1 : 0,
			existing_stores: stores.length ? 1 : 0,
			create_registers: possible ? 1 : 0,
		});
	}

	if (automatic) {
		dialog.set_secondary_action_label(__("Not Now"));
		dialog.set_secondary_action(() => dialog.hide());
		// Ask again in the next browser session, not on every page load.
		dialog.on_hide = () => sessionStorage.setItem(RETAIL_STORE_SETUP_LATER, "1");
	}
	await load_registers();
	dialog.show();
};

$(document).on("app_ready", () => {
	if (!frappe.boot.retail_store_needs_stores || sessionStorage.getItem(RETAIL_STORE_SETUP_LATER)) return;
	retail_store.set_up_stores({ automatic: true });
});
