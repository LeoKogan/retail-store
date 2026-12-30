"""Seed configurable manual discount limits.

Store Manager is unlimited. Roles not listed use 25%. Promotions ignore the limit.
Existing rows are kept.
"""

import frappe


def execute():
	if not frappe.db.exists("DocType", "Discount Limit Role"):
		return
	meta = frappe.get_meta("Retail Store Settings")
	if meta.has_field("default_manual_discount_limit"):
		from retail_store.pos.discounts import saved_limit

		if saved_limit("default_manual_discount_limit") is None:
			frappe.db.set_single_value("Retail Store Settings", "default_manual_discount_limit", 25)
	if meta.has_field("promotions_ignore_discount_limit"):
		from retail_store.pos.discounts import saved_limit

		if saved_limit("promotions_ignore_discount_limit") is None:
			frappe.db.set_single_value("Retail Store Settings", "promotions_ignore_discount_limit", 1)
	if not meta.has_field("discount_limits_by_role"):
		return
	if not frappe.db.exists("Role", "Store Manager"):
		return
	existing = frappe.get_all(
		"Discount Limit Role",
		filters={"parent": "Retail Store Settings", "parenttype": "Retail Store Settings", "role": "Store Manager"},
		pluck="name",
	)
	if existing:
		return
	doc = frappe.get_doc("Retail Store Settings")
	doc.append("discount_limits_by_role", {"role": "Store Manager", "unlimited": 1, "max_manual_discount": 0})
	doc.flags.ignore_permissions = True
	doc.save(ignore_permissions=True)
