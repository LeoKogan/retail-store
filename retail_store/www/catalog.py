"""Catalog back office at /catalog."""

import frappe

from retail_store.pos.access import require_catalog


def get_context(context):
	from retail_store.assets import set_asset_context

	set_asset_context(context)
	if frappe.session.user == "Guest":
		frappe.local.flags.redirect_location = "/login?redirect-to=/catalog"
		raise frappe.Redirect
	require_catalog()
	context.no_cache = 1
	context.show_sidebar = True
	context.website_sidebar = "Employee Side Bar"
	context.no_header = 0
	context.full_width = 0
	context.title = "Catalog"
	from retail_store.catalog_features import SHOW_PRICE_BOOKS

	context.show_price_books = 1 if SHOW_PRICE_BOOKS else 0
	context.csrf_token = frappe.sessions.get_csrf_token()
