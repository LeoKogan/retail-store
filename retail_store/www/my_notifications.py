"""Self-service notification choices at /my-notifications."""

import frappe

from retail_store.staff_notifications import require_staff_user


def get_context(context):
	if frappe.session.user == "Guest":
		frappe.local.flags.redirect_location = "/login?redirect-to=/my-notifications"
		raise frappe.Redirect
	require_staff_user()

	from retail_store.assets import set_asset_context

	set_asset_context(context)
	context.no_cache = 1
	context.retail_menu_page = True
	context.show_sidebar = True
	context.website_sidebar = "Employee Side Bar"
	context.title = "My Notifications"
	context.csrf_token = frappe.sessions.get_csrf_token()
