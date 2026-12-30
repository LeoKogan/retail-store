
"""Line notes and manual whole-sale discount fields for the web register."""

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields


def execute():
	item_fields = [{
		"fieldname": "retail_line_note",
		"label": "Line Note",
		"fieldtype": "Small Text",
		"insert_after": "description",
		"read_only": 1,
	}]
	for dt in ("Sales Invoice Item", "POS Invoice Item"):
		if frappe.db.exists("DocType", dt):
			create_custom_fields({dt: item_fields}, update=True)

	sale_fields = [
		{
			"fieldname": "retail_manual_discount_percentage",
			"label": "Manual Sale Discount %",
			"fieldtype": "Percent",
			"insert_after": "discount_amount",
			"read_only": 1,
		},
		{
			"fieldname": "retail_manual_discount_amount",
			"label": "Manual Sale Discount $",
			"fieldtype": "Currency",
			"insert_after": "retail_manual_discount_percentage",
			"read_only": 1,
		},
	]
	for dt in ("Sales Invoice", "POS Invoice"):
		if frappe.db.exists("DocType", dt):
			create_custom_fields({dt: sale_fields}, update=True)
