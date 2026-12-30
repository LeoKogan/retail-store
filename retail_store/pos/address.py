"""Let till staff sell without the right to read addresses.

ERPNext puts the company's and the customer's address on every sale, and refuses the sale to
people who may not read Address. Granting that would open every customer's and consignor's
address to them. Here they see the company's own address, and a customer's address that they
may not read is left off the sale.
"""

import frappe

OWN = ("Company", "Warehouse")
TILL_DOCTYPES = ("POS Invoice", "Sales Invoice")
CUSTOMER_FIELDS = ("customer_address", "address_display", "shipping_address_name", "shipping_address")


@frappe.whitelist()
def get_address_display(address_dict: dict | str | None = None) -> str | None:
	"""Replaces Frappe's method of the same name (override_whitelisted_methods in hooks.py)."""
	from frappe.contacts.doctype.address.address import get_address_display as standard
	from frappe.contacts.doctype.address.address import render_address

	if (
		isinstance(address_dict, str)
		and is_company_address(address_dict)
		and frappe.has_permission("POS Profile", "read")
	):
		return render_address(address_dict, check_permissions=False)
	return standard(address_dict)


def is_company_address(name):
	"""The address a company puts on its sales, or one that is linked to nobody else, such as a customer."""
	from frappe.contacts.doctype.address.address import get_default_address

	links = frappe.get_all(
		"Dynamic Link",
		filters={"parenttype": "Address", "parent": name},
		fields=["link_doctype", "link_name"],
	)
	companies = [link.link_name for link in links if link.link_doctype == "Company"]
	if any(get_default_address("Company", company) == name for company in companies):
		return True
	return bool(companies) and all(link.link_doctype in OWN for link in links)


def has_hidden_address(customer):
	"""The customer has an address that ERPNext would put on the sale and this user may not read."""
	from erpnext.accounts.party import get_party_shipping_address
	from frappe.contacts.doctype.address.address import get_default_address

	names = {get_default_address("Customer", customer), get_party_shipping_address("Customer", customer)}
	return any(name and not frappe.has_permission("Address", "read", doc=name) for name in names)


def check_customer(customer, company):
	"""ERPNext's own checks on the customer, which it skips together with those on the address."""
	from erpnext.accounts.party import validate_party_company

	ptype = "select" if frappe.only_has_select_perm("Customer") else "read"
	frappe.has_permission("Customer", ptype, customer, throw=True)
	validate_party_company("Customer", customer, company)


@frappe.whitelist()
def get_party_details(party: str | None = None, party_type: str = "Customer", **kwargs):
	"""Replaces ERPNext's method of the same name (override_whitelisted_methods in hooks.py)."""
	from erpnext.accounts import party as standard

	kwargs.pop("cmd", None)
	pos_profile = kwargs.get("pos_profile")
	if not (
		party
		and party_type == "Customer"
		and pos_profile
		and kwargs.get("doctype") in TILL_DOCTYPES
		and frappe.has_permission("POS Profile", "read", doc=pos_profile)
		and has_hidden_address(party)
	):
		return standard.get_party_details(party=party, party_type=party_type, **kwargs)

	company = frappe.db.get_value("POS Profile", pos_profile, "company")
	check_customer(party, company)
	fallback = kwargs.pop("fallback_tax_template", False)
	for field in ("ignore_permissions", "party_address", "shipping_address", "dispatch_address"):
		kwargs.pop(field, None)
	kwargs["company"] = company
	details = standard._get_party_details(party=party, party_type=party_type, ignore_permissions=True, **kwargs)
	if frappe.utils.cint(fallback) and "taxes_and_charges" not in details:
		details["taxes_and_charges"] = standard.get_fallback_tax_template(kwargs["doctype"], company, pos_profile)
	for field in CUSTOMER_FIELDS:
		details[field] = None
	return details


class TillAddressMixin:
	"""Added to POS Invoice and Sales Invoice (extend_doctype_class in hooks.py)."""

	def set_missing_lead_customer_details(self, for_validate=False):
		if (
			self.flags.ignore_permissions
			or not (self.is_pos and self.pos_profile and self.customer)
			or not has_hidden_address(self.customer)
		):
			return super().set_missing_lead_customer_details(for_validate)

		check_customer(self.customer, self.company)
		# A return keeps the addresses of the sale it belongs to.
		before = {field: self.get(field) for field in CUSTOMER_FIELDS}
		self.flags.ignore_permissions = True
		try:
			super().set_missing_lead_customer_details(for_validate)
		finally:
			self.flags.ignore_permissions = False
		for field, value in before.items():
			self.set(field, value)
