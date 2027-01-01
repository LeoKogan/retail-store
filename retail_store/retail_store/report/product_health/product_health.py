"""Product Health: stock, picture, price and SKU format problems. Report only."""

import frappe
from frappe import _

from retail_store.product_health import enabled_checks, find_issues


def execute(filters=None):
	filters = frappe._dict(filters or {})
	checks = enabled_checks(frappe.get_cached_doc("Retail Store Settings"))
	if filters.get("check"):
		checks = {filters["check"]}
	columns = [
		{"label": _("Check"), "fieldname": "check", "fieldtype": "Data", "width": 170},
		{"label": _("Item"), "fieldname": "item", "fieldtype": "Link", "options": "Item", "width": 180},
		{"label": _("Item Name"), "fieldname": "item_name", "fieldtype": "Data", "width": 240},
		{"label": _("Warehouse"), "fieldname": "warehouse", "fieldtype": "Link", "options": "Warehouse", "width": 180},
		{"label": _("Detail"), "fieldname": "detail", "fieldtype": "Data", "width": 260},
	]
	# Return plain dicts and drop empty rows so the report does not open with a blank line.
	data = []
	for issue in find_issues(checks):
		row = {field: issue.get(field) or "" for field in ("check", "item", "item_name", "warehouse", "detail")}
		if row["item"] or row["check"]:
			data.append(row)
	return columns, data
