"""Receiving suppliers' deliveries at /receiving."""

import frappe

from retail_store.receiving import require_receiver


def get_context(context):
	from retail_store.assets import set_asset_context

	set_asset_context(context)
	if frappe.session.user == "Guest":
		frappe.local.flags.redirect_location = "/login?redirect-to=/receiving"
		raise frappe.Redirect
	require_receiver()
	context.no_cache = 1
	context.show_sidebar = True
	context.website_sidebar = "Employee Side Bar"
	context.no_header = 0
	context.full_width = 0
	context.title = "Receive stock"
	context.csrf_token = frappe.sessions.get_csrf_token()
