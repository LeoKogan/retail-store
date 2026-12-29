"""Grant POS Invoice write rights and hide Clover on each POS Profile."""

import frappe

from retail_store.pos.permissions import grant_till_rights


def execute():
	grant_till_rights(doctypes=["POS Invoice"])
	if not frappe.get_meta("POS Profile").has_field("retail_hidden_payment_modes"):
		return
	for name in frappe.get_all("POS Profile", pluck="name"):
		current = frappe.db.get_value("POS Profile", name, "retail_hidden_payment_modes")
		if current:
			continue
		modes = frappe.get_all(
			"POS Payment Method",
			filters={"parent": name, "parenttype": "POS Profile"},
			pluck="mode_of_payment",
		)
		hidden = [m for m in modes if m and "clover" in m.lower()]
		if hidden:
			frappe.db.set_value(
				"POS Profile", name, "retail_hidden_payment_modes", ", ".join(hidden), update_modified=False
			)
