"""Add a customer from the POS with just a name, phone and email.

Customer group and territory come from the POS Profile and Selling Settings,
so the cashier never sees those fields. ERPNext makes the primary Contact
itself when mobile_no / email_id are set on a new Customer.

The Customer is inserted with the caller's own permissions, the same as
ERPNext's own "create new customer" path.
"""

from __future__ import annotations

import re

import frappe
from frappe import _


def _digits(value: str) -> str:
	return re.sub(r"\D", "", value or "")


def _find_existing(mobile_no: str | None, email_id: str | None) -> dict | None:
	"""A customer that already has this email or phone, so it is not entered twice."""
	if email_id:
		name = frappe.db.get_value("Customer", {"email_id": email_id, "disabled": 0}, "name")
		if name:
			return {"name": name, "matched_on": "email"}
	digits = _digits(mobile_no)
	# Compare the last 10 digits so "+1 (403) 555-0101" matches "4035550101".
	if len(digits) >= 7:
		tail = digits[-10:]
		candidates = frappe.get_all(
			"Customer",
			filters={"mobile_no": ["like", f"%{tail[-4:]}%"], "disabled": 0},
			fields=["name", "mobile_no"],
			limit=50,
		)
		for c in candidates:
			if _digits(c.mobile_no)[-10:] == tail:
				return {"name": c.name, "matched_on": "phone"}
	return None


def _defaults(pos_profile: str | None) -> tuple[str, str]:
	group = None
	if pos_profile:
		group = frappe.db.get_value(
			"POS Customer Group",
			{"parent": pos_profile, "parenttype": "POS Profile"},
			"customer_group",
			order_by="idx asc",
		)
	group = group or frappe.db.get_single_value("Selling Settings", "customer_group")
	territory = frappe.db.get_single_value("Selling Settings", "territory")
	if not group:
		group = frappe.db.get_value("Customer Group", {"is_group": 0}, "name", order_by="lft asc")
	if not territory:
		territory = frappe.db.get_value("Territory", {"is_group": 0}, "name", order_by="lft asc")
	if not group or not territory:
		frappe.throw(
			_("Set a default Customer Group and Territory in Selling Settings first."),
			title=_("Missing defaults"),
		)
	return group, territory


@frappe.whitelist(methods=["POST"])
def quick_create_customer(
	customer_name: str | None = None,
	mobile_no: str | None = None,
	email_id: str | None = None,
	pos_profile: str | None = None,
	allow_duplicate: int | str = 0,
	first_name: str | None = None,
	last_name: str | None = None,
	company_name: str | None = None,
	customer_group: str | None = None,
	phone: str | None = None,
	note: str | None = None,
	street: str | None = None,
	city: str | None = None,
	state: str | None = None,
	pincode: str | None = None,
	country: str | None = None,
) -> dict:
	"""Returns {"customer": name} or, when a match exists and allow_duplicate
	is not set, {"existing": name, "matched_on": "email"|"phone"}."""
	frappe.has_permission("Customer", "create", throw=True)
	if pos_profile:
		from erpnext.selling.page.point_of_sale.point_of_sale import check_pos_profile_access

		check_pos_profile_access(pos_profile)

	first_name = (first_name or "").strip()
	last_name = (last_name or "").strip()
	company_name = (company_name or "").strip()
	customer_name = (customer_name or "").strip() or " ".join(p for p in (first_name, last_name) if p) or company_name
	mobile_no = (mobile_no or phone or "").strip() or None
	email_id = (email_id or "").strip().lower() or None
	if not customer_name:
		frappe.throw(_("Enter the customer's name."))
	if email_id and not frappe.utils.validate_email_address(email_id):
		frappe.throw(_("{0} is not a valid email address.").format(frappe.bold(email_id)))

	if not frappe.utils.cint(allow_duplicate):
		existing = _find_existing(mobile_no, email_id)
		if existing:
			customer = frappe.db.get_value(
				"Customer", existing["name"], ["name", "customer_name"], as_dict=True
			)
			return {
				"existing": customer.name,
				"existing_name": customer.customer_name,
				"matched_on": existing["matched_on"],
			}

	group, territory = _defaults(pos_profile)
	if customer_group and frappe.db.exists("Customer Group", customer_group):
		group = customer_group
	doc = frappe.get_doc(
		{
			"doctype": "Customer",
			"customer_name": customer_name,
			"customer_type": "Company" if company_name and not (first_name or last_name) else "Individual",
			"customer_group": group,
			"territory": territory,
			"mobile_no": mobile_no,
			"email_id": email_id,
			"customer_details": (note or "").strip() or None,
		}
	)
	doc.insert()
	if street or city:
		from retail_store.site_branding import customer_defaults

		defaults = customer_defaults(pos_profile)
		address = frappe.get_doc(
			{
				"doctype": "Address",
				"address_title": customer_name,
				"address_type": "Shipping",
				"address_line1": (street or "").strip() or city,
				"city": (city or "").strip() or defaults["city"],
				"state": (state or "").strip() or None,
				"pincode": (pincode or "").strip() or None,
				"country": (country or "").strip() or defaults["country"],
				"links": [{"link_doctype": "Customer", "link_name": doc.name}],
			}
		)
		# Till roles have no rights on Address on purpose, so it is saved for them here.
		address.insert(ignore_permissions=True)
	return {"customer": doc.name, "customer_name": doc.customer_name}


@frappe.whitelist()
def list_customers(query: str = "") -> list[dict]:
	"""Minimal customer list for the staff portal."""
	from retail_store.pos.access import require_till

	require_till()
	query = (query or "").strip()
	filters = {}
	or_filters = None
	if query:
		or_filters = [
			["customer_name", "like", f"%{query}%"],
			["name", "like", f"%{query}%"],
			["email_id", "like", f"%{query}%"],
			["mobile_no", "like", f"%{query}%"],
		]
	return frappe.get_all(
		"Customer",
		filters=filters,
		or_filters=or_filters,
		fields=["name", "customer_name", "customer_group", "email_id", "mobile_no"],
		order_by="customer_name asc",
		limit=100,
	)
