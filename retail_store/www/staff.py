# Employee website landing page.
from html import escape

import frappe

from retail_store.menu import get_menu
from retail_store.staff import is_staff


def get_context(context):
	user = frappe.session.user
	if user == "Guest":
		frappe.local.flags.redirect_location = "/login?redirect-to=/staff"
		raise frappe.Redirect

	if not is_staff(user):
		raise frappe.PermissionError(frappe._("The staff portal is only available to staff."))

	from retail_store.assets import set_asset_context

	set_asset_context(context)
	context.retail_menu_page = True
	menu = get_menu()
	context.title = "Staff portal"
	company = frappe.db.get_default("company")
	context.brand_html = escape(company) if company else "Retail"
	context.first_name = frappe.db.get_value("User", user, "first_name") or frappe.utils.get_fullname(user) or user
	context.portal_role = menu["role"]
	# The menu entries with a hint, as cards.
	context.staff_sections = [
		{"title": section["title"], "cards": [item for item in section["items"] if item["hint"]]}
		for section in menu["sections"]
	]
