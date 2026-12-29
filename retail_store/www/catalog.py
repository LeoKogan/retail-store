"""Catalog back office at /catalog."""

import frappe

from retail_store.pos.access import require_catalog


def get_context(context):
	if frappe.session.user == "Guest":
		frappe.local.flags.redirect_location = "/login?redirect-to=/catalog"
		raise frappe.Redirect
	require_catalog()
	context.no_cache = 1
	context.show_sidebar = False
	context.no_header = 1
	context.full_width = 1
	context.title = "Catalog"
	context.csrf_token = frappe.sessions.get_csrf_token()
