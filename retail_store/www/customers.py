"""Customer list at /customers."""

import frappe

from retail_store.pos.access import require_till


def get_context(context):
	from retail_store.assets import set_asset_context

	set_asset_context(context)
	if frappe.session.user == "Guest":
		frappe.local.flags.redirect_location = "/login?redirect-to=/customers"
		raise frappe.Redirect
	require_till()
	context.no_cache = 1
	context.show_sidebar = True
	context.website_sidebar = "Employee Side Bar"
	context.no_header = 0
	context.full_width = 0
	context.title = "Customers"
	context.csrf_token = frappe.sessions.get_csrf_token()
