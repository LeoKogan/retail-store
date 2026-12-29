"""Let till users edit discounts and rates, and set the role discount limits.

ERPNext's POS Profile switches "Allow User to Edit Discount" and "Allow User to
Edit Rate" are off by default, so the till refused any discount. They are turned
on for every POS Profile; the limit per role is then enforced on save by
retail_store.pos.discounts.

New POS Profiles start with both switches on as well, through a Property Setter
that changes their default from 0 to 1.

Safe to run again: only switches that are off are changed, and a limit is only
filled in when it is empty.
"""

import frappe

from retail_store.pos.discounts import DEFAULT_EMPLOYEE_LIMIT, DEFAULT_MANAGER_LIMIT

PROFILE_SWITCHES = ("allow_discount_change", "allow_rate_change")
LIMITS = {
	"max_discount_employee": DEFAULT_EMPLOYEE_LIMIT,
	"max_discount_manager": DEFAULT_MANAGER_LIMIT,
}


def execute():
	allow_discount_editing_on_pos_profiles()
	default_new_pos_profiles_to_allow_discounts()
	set_default_limits()


def allow_discount_editing_on_pos_profiles():
	if not frappe.db.table_exists("POS Profile"):
		return
	for fieldname in PROFILE_SWITCHES:
		frappe.db.set_value("POS Profile", {fieldname: 0}, fieldname, 1, update_modified=False)


def default_new_pos_profiles_to_allow_discounts():
	from frappe.custom.doctype.property_setter.property_setter import make_property_setter

	for fieldname in PROFILE_SWITCHES:
		existing = frappe.db.get_value(
			"Property Setter",
			{"doc_type": "POS Profile", "field_name": fieldname, "property": "default"},
			["name", "value"],
			as_dict=True,
		)
		if existing:
			# Someone chose another default on purpose: leave it.
			continue
		make_property_setter(
			"POS Profile", fieldname, "default", "1", "Text", validate_fields_for_doctype=False
		)


def set_default_limits():
	meta = frappe.get_meta("Retail Store Settings")
	for fieldname, default in LIMITS.items():
		if not meta.has_field(fieldname):
			continue
		current = frappe.db.get_single_value("Retail Store Settings", fieldname)
		if current in (None, ""):
			frappe.db.set_single_value("Retail Store Settings", fieldname, default)
