"""Inventory counts at /inventory-count."""

import frappe

from retail_store.inventory_count import require_counter


def get_context(context):
	from retail_store.assets import set_asset_context

	set_asset_context(context)
	if frappe.session.user == "Guest":
		frappe.local.flags.redirect_location = "/login?redirect-to=/inventory-count"
		raise frappe.Redirect
	require_counter()
	context.no_cache = 1
	context.show_sidebar = True
	context.website_sidebar = "Employee Side Bar"
	context.no_header = 0
	context.full_width = 0
	context.title = "Inventory counts"
	context.csrf_token = frappe.sessions.get_csrf_token()
