"""Publish priced Webshop variants and enable variant selection. Idempotent."""

import frappe


def execute():
	if "webshop" not in frappe.get_installed_apps():
		return
	from retail_store.webshop.setup import ensure_portal_permissions, ensure_test_item, setup_variants

	try:
		setup_variants()
	except Exception as exc:
		queue_overloaded = getattr(frappe, "QueueOverloaded", None) or getattr(
			getattr(frappe, "exceptions", None), "QueueOverloaded", None
		)
		if isinstance(queue_overloaded, type) and isinstance(exc, queue_overloaded):
			frappe.log_error(title="Webshop variant setup skipped: queue overloaded")
		else:
			frappe.log_error(title="Webshop variant setup")
	try:
		ensure_portal_permissions()
	except Exception:
		frappe.log_error(title="Webshop portal permissions")
	try:
		ensure_test_item()
	except Exception:
		frappe.log_error(title="Webshop test item setup")
