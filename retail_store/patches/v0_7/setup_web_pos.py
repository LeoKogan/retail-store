"""Grant POS Invoice write rights and hide Clover on each POS Profile."""

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

from retail_store.pos.permissions import grant_till_rights


def ensure_hidden_payment_modes_field():
	"""POS Profile > Hidden Payment Modes. Created here so migrate does not depend on fixture shape."""
	create_custom_fields(
		{
			"POS Profile": [
				{
					"fieldname": "retail_hidden_payment_modes",
					"label": "Hidden Payment Modes",
					"fieldtype": "Small Text",
					"insert_after": "payments",
					"description": "Comma-separated Mode of Payment names to hide on the web register. The mode stays on the profile for historical sales. Leave blank to hide any mode whose name contains Clover.",
				}
			]
		},
		update=True,
	)
	frappe.clear_cache(doctype="POS Profile")


def execute():
	grant_till_rights(doctypes=["POS Invoice"])
	ensure_hidden_payment_modes_field()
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
