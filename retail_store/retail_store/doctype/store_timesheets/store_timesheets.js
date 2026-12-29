// Time worked after an approval is on a second timesheet. Point managers from one to the other.
frappe.ui.form.on("Store Timesheets", {
	refresh(frm) {
		frm.set_intro("");
		if (frm.is_new() || frm.doc.docstatus === 2 || !frm.doc.employee || !frm.doc.payroll_period) return;
		const name = frm.doc.name;
		frappe.db
			.get_list("Store Timesheets", {
				filters: {
					employee: frm.doc.employee,
					payroll_period: frm.doc.payroll_period,
					docstatus: frm.doc.docstatus ? 0 : 1,
					name: ["!=", name],
				},
				fields: ["name"],
			})
			.then((rows) => {
				if (!rows.length || frm.doc.name !== name) return;
				const links = rows.map((row) => frappe.utils.get_form_link("Store Timesheets", row.name, true)).join(", ");
				frm.set_intro(
					frm.doc.docstatus
						? __("This person worked more after this timesheet was approved. Approve that time here: {0}", [links])
						: __("An earlier timesheet for this period is already approved: {0}. This one only has the time after it. Submit it to approve that time too.", [links]),
					"orange"
				);
			});
	},
});
