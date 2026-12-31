frappe.ui.form.on("Retail Store Settings", {
	setup(frm) {
		frm.set_query("outlet_warehouse_group", () => ({ filters: { is_group: 1 } }));
		frm.set_query("contra_account", "default_till_cash_contra_accounts", (doc, cdt, cdn) => ({
			filters: { company: locals[cdt][cdn].company, is_group: 0, disabled: 0 },
		}));
		frm.set_query("store_credit_offset_account", () => ({
			filters: { is_group: 0, account_type: ["not in", ["Receivable", "Payable"]] },
		}));
	},

	refresh(frm) {
		if (!frm.perm[0]?.write) return;
		frm.add_custom_button(__("Notification Settings"), () => frappe.set_route("List", "Staff Notification Type"));
		frm.add_custom_button(__("Set Up Stores"), () => retail_store.set_up_stores());
		frm.add_custom_button(__("Set Up Till Cash Accounts"), () => {
			if (frm.is_dirty()) {
				frappe.msgprint(__("Save Retail Store Settings first."));
				return;
			}
			frappe.prompt([{
				fieldname: "company", fieldtype: "Link", options: "Company",
				label: __("Company"), reqd: 1,
				default: frappe.defaults.get_user_default("Company"),
			}], async ({ company }) => {
				const { message } = await frappe.call({
					method: "retail_store.till_cash_setup.fill_till_cash_accounts",
					args: { company }, freeze: true,
				});
				if (!message) return;
				await frm.reload_doc();
				let text = __("Till cash accounts are set up. Existing mappings were kept.");
				if (message.missing.length) {
					text += "<br>" + __("Check these accounts: {0}", [frappe.utils.escape_html(message.missing.join(", "))]);
				}
				frappe.msgprint(text);
			}, __("Set Up Till Cash Accounts"), __("Set Up"));
		});
		frm.add_custom_button(__("Set Up Store Credit"), () => set_up_store_credit(frm));
		frm.add_custom_button(__("Set Up Gift Cards"), () => set_up_gift_cards(frm));
	},
});

function set_up_store_credit(frm) {
	frappe.prompt(
		[
			{
				fieldname: "company",
				fieldtype: "Link",
				options: "Company",
				label: __("Company"),
				reqd: 1,
				default: frappe.defaults.get_user_default("Company"),
			},
			{
				fieldname: "info",
				fieldtype: "HTML",
				options: `<p class="text-muted">${__(
					"This adds a Store Credit payment method, a liability account for what you owe customers and an expense account for credit you give, then offers Store Credit on every till of this company. Anything that already exists is kept."
				)}</p>`,
			},
		],
		async ({ company }) => {
			const { message } = await frappe.call({
				method: "retail_store.store_credit_setup.set_up_store_credit",
				args: { company },
				freeze: true,
			});
			if (!message) return;
			await frm.reload_doc();
			frappe.msgprint({
				title: __("Store credit is ready"),
				indicator: "green",
				message: message.pos_profiles.length
					? __("Tills that now offer it: {0}. Reload any till that is open.", [
							message.pos_profiles.map(frappe.utils.escape_html).join(", "),
					  ])
					: __("This company has no POS Profile yet. Add Store Credit to its payment methods when you create one."),
			});
		},
		__("Set Up Store Credit"),
		__("Set Up")
	);
}

function set_up_gift_cards(frm) {
	frappe.prompt(
		[
			{
				fieldname: "company",
				fieldtype: "Link",
				options: "Company",
				label: __("Company"),
				reqd: 1,
				default: frappe.defaults.get_user_default("Company"),
			},
		],
		async ({ company }) => {
			const { message } = await frappe.call({
				method: "retail_store.pos.gift_card_setup.set_up_gift_cards",
				args: { company },
				freeze: true,
			});
			if (!message) return;
			await frm.reload_doc();
			frappe.msgprint({
				title: __("Gift cards are ready"),
				indicator: "green",
				message: __("Payment method: {0}", [frappe.utils.escape_html(message.mode_of_payment)]),
			});
		},
		__("Set Up Gift Cards"),
		__("Set Up")
	);
}
