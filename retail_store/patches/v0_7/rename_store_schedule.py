"""Store Schedule becomes Store Shift, and the hours table loses "Hard Target Sales" from its name.

Runs before the DocTypes are synced, so that the records move along. Also lets go of three
DocTypes that nothing used: frappe removes them later in the migration. One that holds
records is kept, as a custom DocType.
"""

import frappe
from frappe.custom.doctype.custom_field.custom_field import rename_fieldname

DOCTYPES = {
	"Store Schedule": "Store Shift",
	"Store Outlet Hours and Hard Target Sales": "Store Outlet Hours",
}
UNUSED = ("Store Roster Schedule", "Store Shift Assignment", "Store Shift Type")
SERVER_SCRIPTS = {
	"Roll Store Schedule to Next Payroll Period": "Roll Store Shifts to Next Payroll Period",
	"Store Schedule Lock Past Shifts (Delete)": "Store Shift Lock Past Shifts (Delete)",
	"Store Schedule Lock Past Shifts (Save)": "Store Shift Lock Past Shifts (Save)",
}


def execute():
	for old, new in DOCTYPES.items():
		rename("DocType", old, new)
	for old, new in SERVER_SCRIPTS.items():
		rename("Server Script", old, new)

	field = "Employee Checkin-store_schedule"
	if frappe.db.exists("Custom Field", field):
		rename_fieldname(field, "store_shift")
		rename("Custom Field", field, "Employee Checkin-store_shift")

	for doctype in UNUSED:
		if frappe.db.exists("DocType", {"name": doctype, "custom": 0}) and frappe.db.table_exists(doctype):
			count = frappe.db.count(doctype)
			if count:
				frappe.db.set_value("DocType", doctype, "custom", 1)
				message = f"{doctype} is no longer part of Retail Store. It was kept because it holds {count} record(s)."
				print(message)
				frappe.log_error(title=f"Retail Store: {doctype} was kept", message=message)
	frappe.clear_cache()


def rename(doctype, old, new):
	if frappe.db.exists(doctype, old) and not frappe.db.exists(doctype, new):
		frappe.rename_doc(doctype, old, new, force=True, show_alert=False)
