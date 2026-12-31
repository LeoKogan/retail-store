"""Publish priced Webshop variants and enable variant selection. Idempotent."""

import frappe


def execute():
	if "webshop" not in frappe.get_installed_apps():
		return
	from retail_store.webshop.setup import ensure_portal_permissions, ensure_test_item, setup_variants

	setup_variants()
	ensure_portal_permissions()
	ensure_test_item()
