"""Customer-facing cart mirror at /register-display."""

import frappe

from retail_store.pos.access import require_till


def get_context(context):
	from retail_store.assets import set_asset_context

	set_asset_context(context)
	if frappe.session.user == "Guest":
		frappe.local.flags.redirect_location = "/login?redirect-to=/register-display"
		raise frappe.Redirect
	require_till()
	context.no_cache = 1
	context.show_sidebar = False
	context.no_header = 1
	context.full_width = 1
	context.title = "Customer display"
	context.csrf_token = frappe.sessions.get_csrf_token()
