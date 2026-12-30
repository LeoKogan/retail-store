frappe.ui.form.on("Store Credit Entry", {
	setup(frm) {
		frm.set_query("offset_account", () => ({
			filters: {
				company: frm.doc.company,
				is_group: 0,
				account_type: ["not in", ["Receivable", "Payable"]],
			},
		}));
	},
});
