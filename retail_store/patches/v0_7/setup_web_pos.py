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
	# Sales Invoice mode parks and logs discounts on Sales Invoice, same fields as POS Invoice.
	sale_fields = []
	for fieldname, label, fieldtype, options in (
		("retail_parked", "Parked Sale", "Check", None),
		("retail_device_id", "Parked On Device", "Data", None),
		("retail_opening_entry", "Parked Opening Entry", "Link", "POS Opening Entry"),
		("retail_park_note", "Park Note", "Small Text", None),
		("retail_discount_log", "Discount Log", "Small Text", None),
		("retail_discount_applied_by", "Discount Applied By", "Link", "User"),
		("retail_pricing_rule", "Selected Pricing Rule", "Link", "Pricing Rule"),
	):
		row = {
			"fieldname": fieldname,
			"label": label,
			"fieldtype": fieldtype,
			"insert_after": "pos_profile",
			"read_only": 1,
			"no_copy": 1,
		}
		if options:
			row["options"] = options
		sale_fields.append(row)
	create_custom_fields({"Sales Invoice": sale_fields}, update=True)
	frappe.clear_cache(doctype="Sales Invoice")


def ensure_line_note_field():
	fields = []
	for dt in ("Sales Invoice Item", "POS Invoice Item"):
		if frappe.db.exists("DocType", dt):
			fields.append({
				"fieldname": "retail_line_note",
				"label": "Line Note",
				"fieldtype": "Small Text",
				"insert_after": "description",
			})
			create_custom_fields({dt: [fields[-1]]}, update=True)


def execute():
	ensure_line_note_field()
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
