"""Product Health: stock, picture, price and SKU format problems. Report only."""

import frappe
from frappe import _

from retail_store.product_health import enabled_checks, find_issues


def execute(filters=None):
	filters = filters or {}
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
	return columns, find_issues(checks)
