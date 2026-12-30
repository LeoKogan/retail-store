"""Web register at /register. Cashiers must be signed in."""

import frappe

from retail_store.pos.access import require_till


def get_context(context):
	from retail_store.assets import set_asset_context

	set_asset_context(context)
	if frappe.session.user == "Guest":
		frappe.local.flags.redirect_location = "/login?redirect-to=/register"
		raise frappe.Redirect
	require_till()
	context.no_cache = 1
	context.show_sidebar = True
	context.website_sidebar = "Employee Side Bar"
	context.no_header = 0
	context.full_width = 0
	context.title = "Register"
	context.csrf_token = frappe.sessions.get_csrf_token()
	from frappe.utils import get_assets_json

	context.boot = {
		"csrf_token": context.csrf_token,
		"user": frappe.session.user,
		"assets_json": get_assets_json(),
	}
