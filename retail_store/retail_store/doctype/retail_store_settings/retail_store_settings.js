frappe.ui.form.on("Retail Store Settings", {
	setup(frm) {
		frm.set_query("outlet_warehouse_group", () => ({ filters: { is_group: 1 } }));
		frm.set_query("store_credit_offset_account", () => ({
			filters: { is_group: 0, account_type: ["not in", ["Receivable", "Payable"]] },
		}));
	},

	refresh(frm) {
		if (!frm.perm[0]?.write) return;
		frm.add_custom_button(__("Set Up Stores"), () => retail_store.set_up_stores());
		frm.add_custom_button(__("Set Up Store Credit"), () => set_up_store_credit(frm));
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
