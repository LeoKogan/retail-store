"""Every register starts each sale with the walk-in customer selected.

ERPNext selects the POS Profile's Customer on a new sale, so each profile needs one. The
cashier can still pick another customer. The walk-in customer is shared by everyone, so it
holds no store credit (store_credit.py) and earns no loyalty points (here).
"""

import frappe
from frappe import _

NAME = "Walk-in Customer"


def set_default_customer(doc, method=None):
	"""doc_events hook: POS Profile.before_validate."""
	if not doc.customer:
		doc.customer = get_or_create_walk_in_customer()


def find_walk_in_customer():
	"""The one with the usual name, or else the one that several registers share.

	A customer on a single register may be a real person, so it isn't taken as the walk-in one.
	"""
	named = frappe.db.get_value(
		"Customer",
		{"customer_name": ["in", [NAME, "Walk-In", "Walk In", "Walk In Customer", "Walkin Customer"]], "disabled": 0},
		order_by="creation",
	)
	if named:
		return named
	used = frappe.get_all(
		"POS Profile", filters={"customer": ["is", "set"], "disabled": 0}, pluck="customer", order_by="creation"
	)
	shared = [name for name in used if used.count(name) > 1 and not frappe.db.get_value("Customer", name, "disabled")]
	return max(shared, key=shared.count) if shared else None


def get_or_create_walk_in_customer():
	existing = find_walk_in_customer()
	if existing:
		return existing

	from retail_store.pos.customer import _defaults

	group, territory = _defaults(None)
	doc = frappe.get_doc(
		{
			"doctype": "Customer",
			"customer_name": NAME,
			"customer_type": "Individual",
			"customer_group": group,
			"territory": territory,
		}
	)
	# Whoever may save a register may lack the right to add customers.
	return doc.insert(ignore_permissions=True).name


def skip_loyalty_points(doc, method=None):
	"""doc_events hook: validate on till invoices."""
	from retail_store.store_credit import is_walk_in_customer

	if not is_walk_in_customer(doc.customer):
		return
	if doc.is_return:
		# ERPNext awards the original sale's points again, even if it never had any.
		earned = doc.return_against and frappe.db.exists(
			"Loyalty Point Entry", {"invoice_type": doc.doctype, "invoice": doc.return_against}
		)
		if not earned:
			doc.loyalty_program = None
		return
	if doc.redeem_loyalty_points:
		frappe.throw(
			_("Choose the customer first. {0} can't use loyalty points.").format(frappe.bold(doc.customer))
		)
	doc.loyalty_program = None
