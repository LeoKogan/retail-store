"""The store's settings on the standard ERPNext Employee (custom fields, tab Store & Commissions).

The commission rates, pay type and hourly rate are on permission level 2: HR reads and
changes them, both store manager roles read them. Everybody else sees the other fields only.
"""

import frappe
from frappe.permissions import add_permission, update_permission_property

# Not 1: Frappe HR uses that for the yearly pay (CTC) and lets the role Employee read it.
PAY_LEVEL = 2
PAY_RIGHTS = {
	"HR User": ("read", "write"),
	"HR Manager": ("read", "write"),
	"Store Manager": ("read",),
	"Sales Store Manager": ("read",),
}
DEFAULT_RIGHTS = ("read", "export")  # ticked by default on a new Custom DocPerm row


def set_preferred_name(doc, method=None):
	"""Employee validate."""
	if not doc.get("preferred_name"):
		doc.preferred_name = doc.get("first_name") or doc.get("employee_name") or doc.get("name")


def get_shift_details(employee):
	"""Name and email address for the shifts of an employee."""
	row = frappe.db.get_value(
		"Employee",
		employee,
		["preferred_name", "first_name", "employee_name", "prefered_email", "company_email", "personal_email", "user_id"],
		as_dict=True,
	)
	if not row:
		return None, None
	name = row.preferred_name or row.first_name or row.employee_name or employee
	email = row.prefered_email or row.company_email or row.personal_email or row.user_id
	return name, email if "@" in (email or "") else None


def grant_pay_rights():
	for role, rights in PAY_RIGHTS.items():
		if not frappe.db.exists("Role", role):
			continue
		if not _has_rule(role, 0):
			# Frappe wants a rule on level 0 first. This one only lets them choose an employee.
			_add_rule(role, 0, ("select",))
		if not _has_rule(role, PAY_LEVEL):
			_add_rule(role, PAY_LEVEL, rights)


def _has_rule(role, level):
	doctype = "Custom DocPerm" if frappe.db.exists("Custom DocPerm", {"parent": "Employee"}) else "DocPerm"
	return frappe.db.exists(doctype, {"parent": "Employee", "role": role, "permlevel": level, "if_owner": 0})


def _add_rule(role, level, rights):
	add_permission("Employee", role, level, rights[0])
	for right in (*rights, *DEFAULT_RIGHTS):
		update_permission_property("Employee", role, level, right, int(right in rights), validate=False)
