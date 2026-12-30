"""Move Store Employee Info ("Employee Info" in older versions) onto the standard Employee.

The old table stays in the database. Frappe removes only its DocType.
"""

import json

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields
from frappe.model.utils.rename_field import update_property_setters, update_reports, update_user_settings

from retail_store.employee import grant_pay_rights

OLD_DOCTYPES = ("Store Employee Info", "Employee Info")
# New field on Employee: field on the old record
FIELDS = {
	"preferred_name": "prefered_name",
	"retail_commission_rate": "retail_commission_rate",
	"personal_commission_rate": "personal_commission_rate",
	"pay_type": "pay_type",
	"rate_per_hour": "rate_per_hour",
}
EMAILS = ("prefered_email", "company_email", "personal_email")
OLD_SCRIPTS = (
	("Server Script", "New Employee Sync Creation"),
	("Server Script", "Update Employee Status"),
	("Client Script", "Retail Store Schedule-Form"),
)


def execute():
	add_fields()
	grant_pay_rights()

	employees = {
		row.name: row
		for row in frappe.get_all("Employee", fields=["name", "first_name", "employee_name", *EMAILS])
	}
	moved = set()
	for doctype in OLD_DOCTYPES:
		if frappe.db.table_exists(doctype):
			move_records(doctype, employees, moved)

	# Everyone else starts with the defaults of the fields and their first name.
	for name, employee in employees.items():
		if name not in moved:
			set_name(employee)

	rename_shift_name()
	for doctype, name in OLD_SCRIPTS:
		frappe.delete_doc(doctype, name, ignore_permissions=True, force=True, ignore_missing=True)
	frappe.clear_cache()


def add_fields():
	"""Fixtures are synced after the patches, so add the fields now."""
	with open(frappe.get_app_path("retail_store", "fixtures", "custom_field.json"), encoding="utf-8") as f:
		fields = [
			{key: value for key, value in field.items() if key not in ("name", "doctype", "modified")}
			for field in json.load(f)
			if field["dt"] == "Employee" and not frappe.db.exists("Custom Field", field["name"])
		]
	if fields:
		create_custom_fields({"Employee": fields})


def move_records(doctype, employees, moved):
	# The first one wins, so the newest record of an employee is used.
	for row in frappe.db.sql(f"select * from `tab{doctype}` order by modified desc", as_dict=True):
		name = row.employee or row.name
		if name not in employees:
			continue
		if row.name != name:
			# Shifts and commissions pointed to the old record.
			for used_in in ("Store Shift", "Store Employee Commissions Details"):
				table = frappe.qb.DocType(used_in)
				frappe.qb.update(table).set(table.employee, name).where(table.employee == row.name).run()
		if name in moved:
			continue
		moved.add(name)

		values = {new: row[old] for new, old in FIELDS.items() if row.get(old) is not None}
		if not values.get("preferred_name"):
			values.pop("preferred_name", None)
			set_name(employees[name])
		if row.get("employee_email") and not any(employees[name].get(field) for field in EMAILS):
			values["company_email"] = row.employee_email
		if values:
			frappe.db.set_value("Employee", name, values, update_modified=False)


def set_name(employee):
	if not frappe.db.get_value("Employee", employee.name, "preferred_name"):
		frappe.db.set_value(
			"Employee",
			employee.name,
			"preferred_name",
			employee.first_name or employee.employee_name or employee.name,
			update_modified=False,
		)


def rename_shift_name():
	"""Store Shift: prefered_name is preferred_name now."""
	old, new = "prefered_name", "preferred_name"
	if not frappe.db.has_column("Store Shift", old):
		return
	frappe.db.sql(f"update `tabStore Shift` set `{new}` = coalesce(nullif(`{old}`, ''), `{new}`)")
	update_reports("Store Shift", old, new)
	update_user_settings("Store Shift", old, new)
	update_property_setters("Store Shift", old, new)
	frappe.db.set_value("Notification", {"document_type": "Store Shift", "value_changed": old}, "value_changed", new)
