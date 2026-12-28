"""Who counts as store staff, for the staff web pages and web forms."""

import frappe
from frappe import _

MANAGER_ROLES = {
	"System Manager",
	"HR Manager",
	"HR User",
	"Store Manager",
	"Sales Store Manager",
}

STAFF_ROLES = MANAGER_ROLES | {
	"Employee",
	"Employee Self Service",
	"Sales Associate",
	"Sales Manager",
	# Created by Retail Consignor Management. Harmless on sites without that app.
	"Store Associate",
	"Consignor Manager",
}


def has_any_role(roles, user=None):
	user = user or frappe.session.user
	return user == "Administrator" or bool(roles.intersection(frappe.get_roles(user)))


def is_staff(user=None):
	return has_any_role(STAFF_ROLES, user)


@frappe.whitelist()
def check_staff_access():
	"""Refuse logged-in people who aren't staff, such as consignors and customers.

	The staff Web Pages call this from their context script.
	"""
	if not is_staff():
		raise frappe.PermissionError(_("The staff portal is only available to staff."))


def validate_checkin_employee(doc, method=None):
	"""Employee Checkin validate and on_trash: only managers can touch someone else's check-in."""
	require_own_employee(doc)


def validate_web_form_employee(doc, method=None):
	"""Web forms save without checking document permissions, so check the employee here."""
	if frappe.flags.in_web_form:
		require_own_employee(doc)


def require_own_employee(doc):
	if has_any_role(MANAGER_ROLES):
		return

	employees = {doc.employee}
	if not doc.is_new():
		# Changing the employee must not be a way to take over a colleague's record.
		employees.add(frappe.db.get_value(doc.doctype, doc.name, "employee"))

	for employee in employees:
		if not employee or frappe.db.get_value("Employee", employee, "user_id") != frappe.session.user:
			raise frappe.PermissionError(_("You can only do this for yourself."))
