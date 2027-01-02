"""Who may use the web register and the catalog back office.

The web pages reuse the same store roles as the existing ERPNext POS.
Catalog edits (promotions, price books, brands, and so on) are limited to
store managers and System Manager. Cashiers can still read the catalog
lists they need at the till (items, customers, prices).
"""

from __future__ import annotations

import frappe
from frappe import _

from retail_store.staff import is_staff

TILL_ROLES = {
	"Sales Associate",
	"Store Associate",
	"Store Manager",
	"Sales Store Manager",
	"System Manager",
	"Sales Manager",
}

CATALOG_ROLES = {
	"Store Manager",
	"Sales Store Manager",
	"System Manager",
	"Sales Manager",
	"Item Manager",
	"Stock Manager",
}


def require_login() -> None:
	if frappe.session.user == "Guest":
		frappe.throw(_("Please sign in."), frappe.PermissionError)


def require_till() -> None:
	"""Cashiers and managers who already use the ERPNext till."""
	require_login()
	if frappe.session.user == "Administrator":
		return
	if not is_staff():
		frappe.throw(_("The register is only available to staff."), frappe.PermissionError)
	if not set(frappe.get_roles()).intersection(TILL_ROLES) and not frappe.has_permission(
		"Sales Invoice", "create"
	):
		# Fall back to the DocType right so a site that granted Sales Invoice
		# create to another role can still use the register.
		frappe.has_permission("Sales Invoice", "create", throw=True)


def can_edit_catalog() -> bool:
	return frappe.session.user == "Administrator" or bool(CATALOG_ROLES.intersection(frappe.get_roles()))


def require_catalog(write: bool = False) -> None:
	require_login()
	if frappe.session.user == "Administrator":
		return
	if not is_staff():
		frappe.throw(_("The catalog is only available to staff."), frappe.PermissionError)
	if write and not can_edit_catalog():
		frappe.throw(_("Only store managers can change the catalog."), frappe.PermissionError)


def check_profile(pos_profile: str) -> None:
	from erpnext.selling.page.point_of_sale.point_of_sale import check_pos_profile_access

	if not pos_profile:
		frappe.throw(_("Choose a POS Profile."))
	check_pos_profile_access(pos_profile)


def parse_json(value, default=None):
	if value in (None, ""):
		return default
	if isinstance(value, (dict, list)):
		return value
	return frappe.parse_json(value)


def allow_add_product() -> bool:
	"""New Items stay blocked until Retail Store Settings turns the flag on.

	Default is off: the previous till remains the product master until the
	Feb 1, 2027 cutover, and products sync one way into ERPNext until then.
	"""
	if not frappe.get_meta("Retail Store Settings").has_field("allow_add_product"):
		return False
	return bool(frappe.db.get_single_value("Retail Store Settings", "allow_add_product"))
