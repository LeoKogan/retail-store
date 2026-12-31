"""Portal access for shoppers: own Sales Orders, Payment Requests and related docs.

Lookups use Portal User and Contact links through frappe.db, so they work even
when the Customer role cannot read Customer. A shopper never sees another
customer's records.
"""

from __future__ import annotations

import frappe
SHOPPER_DOCTYPES = (
	"Sales Order",
	"Sales Invoice",
	"Delivery Note",
	"Payment Request",
	"Quotation",
)


def is_website_shopper(user: str | None = None) -> bool:
	user = user or frappe.session.user
	if not user or user in ("Guest", "Administrator"):
		return False
	if frappe.db.get_value("User", user, "user_type") != "Website User":
		return False
	return True


def customers_for_user(user: str | None = None) -> list[str]:
	"""Customers linked to this user through Portal User or Contact."""
	user = user or frappe.session.user
	if not user or user in ("Guest", "Administrator"):
		return []
	found = []
	for name in frappe.get_all(
		"Portal User",
		filters={"user": user, "parenttype": "Customer"},
		pluck="parent",
	):
		if name and name not in found:
			found.append(name)
	contacts = set(frappe.get_all("Contact", filters={"user": user}, pluck="name") or [])
	email = (user or "").lower()
	if email:
		contacts.update(frappe.get_all("Contact", filters={"email_id": email}, pluck="name") or [])
		contacts.update(
			frappe.get_all("Contact Email", filters={"email_id": email}, pluck="parent") or []
		)
	for contact in contacts:
		for name in frappe.get_all(
			"Dynamic Link",
			filters={"parent": contact, "parenttype": "Contact", "link_doctype": "Customer"},
			pluck="link_name",
		):
			if name and name not in found:
				found.append(name)
	return found


def _customer_of(doc) -> str | None:
	if not doc:
		return None
	doctype = doc.doctype if hasattr(doc, "doctype") else doc.get("doctype")
	if doctype == "Quotation":
		if (doc.get("quotation_to") or "") != "Customer":
			return None
		return doc.get("party_name")
	if doctype == "Payment Request":
		party_type = doc.get("party_type")
		if party_type and party_type != "Customer":
			return None
		if doc.get("party"):
			return doc.get("party")
		ref_dt, ref_dn = doc.get("reference_doctype"), doc.get("reference_name")
		if ref_dt and ref_dn and frappe.db.exists(ref_dt, ref_dn):
			return frappe.db.get_value(ref_dt, ref_dn, "customer")
		return None
	return doc.get("customer")


def shopper_owns(doc, user: str | None = None) -> bool:
	user = user or frappe.session.user
	customer = _customer_of(doc)
	if customer and customer in customers_for_user(user):
		return True
	email = (doc.get("contact_email") or doc.get("email_to") or "").lower()
	return bool(email and email == (user or "").lower())


def has_website_permission(doc, ptype="read", user=None, verbose=False):
	user = user or frappe.session.user
	if user == "Administrator":
		return True
	if not is_website_shopper(user):
		try:
			from erpnext.controllers.website_list_for_contact import has_website_permission as erpnext_permission

			return erpnext_permission(doc, ptype, user, verbose=verbose)
		except Exception:
			return bool(frappe.has_permission(doc.doctype, ptype, doc=doc, user=user))
	if ptype not in ("read", "print", "email", "select"):
		return False
	return shopper_owns(doc, user)


def has_permission(doc, ptype="read", user=None, debug=False):
	"""Grant Website Users read of their own portal documents.

	System Users keep the normal ERPNext permission path.
	"""
	user = user or frappe.session.user
	if not is_website_shopper(user):
		# Frappe treats a falsy controller result as a denial, so staff must pass through.
		return True
	if ptype not in ("read", "print", "email", "select"):
		return False
	return shopper_owns(doc, user)


def permission_query(user=None):
	user = user or frappe.session.user
	if not is_website_shopper(user):
		return ""
	customers = customers_for_user(user)
	if not customers:
		return "1=0"
	escaped = ", ".join(frappe.db.escape(c) for c in customers)
	return f"`customer` in ({escaped})"


def payment_request_query(user=None):
	user = user or frappe.session.user
	if not is_website_shopper(user):
		return ""
	customers = customers_for_user(user)
	if not customers:
		return "1=0"
	escaped = ", ".join(frappe.db.escape(c) for c in customers)
	return f"(`party_type` = 'Customer' and `party` in ({escaped}))"


def ensure_shopper_link(user: str | None = None) -> None:
	"""If a Website User has a Contact linked to a Customer, add the Portal User row."""
	user = user or frappe.session.user
	if not is_website_shopper(user):
		return
	if "Customer" not in frappe.get_roles(user):
		try:
			frappe.get_doc("User", user).add_roles("Customer")
		except Exception:
			pass
	for customer in customers_for_user(user):
		if frappe.db.exists("Portal User", {"parent": customer, "parenttype": "Customer", "user": user}):
			continue
		if not frappe.db.exists("Customer", customer):
			continue
		doc = frappe.get_doc("Customer", customer)
		if not any(p.user == user for p in doc.portal_users):
			doc.append("portal_users", {"user": user})
			doc.flags.ignore_permissions = True
			doc.save(ignore_permissions=True)
