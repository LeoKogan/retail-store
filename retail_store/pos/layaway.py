"""Layaway on the web register.

ERPNext has no layaway document. A layaway here is a submitted Sales Order
(standard: holds the items and the customer) plus a POS Layaway record that
tracks deposits taken at the till. Deposits are Payment Entries against the
customer. When the balance reaches zero the cashier completes the layaway
and a POS Invoice is created from the Sales Order.
"""

from __future__ import annotations

import frappe
from frappe import _
from frappe.utils import cint, flt, today

from retail_store.pos.access import check_profile, parse_json, require_till


@frappe.whitelist(methods=["POST"])
def create_layaway(pos_profile: str, customer: str, items=None, deposit=0, mode_of_payment: str | None = None) -> dict:
	require_till()
	check_profile(pos_profile)
	if not customer:
		frappe.throw(_("Add a customer before starting a layaway."))
	items = parse_json(items, [])
	if not items:
		frappe.throw(_("Add at least one item to the layaway."))

	profile = frappe.get_cached_doc("POS Profile", pos_profile)
	so = frappe.new_doc("Sales Order")
	so.customer = customer
	so.company = profile.company
	so.selling_price_list = profile.selling_price_list
	so.transaction_date = today()
	so.delivery_date = today()
	if profile.taxes_and_charges:
		so.taxes_and_charges = profile.taxes_and_charges
	for row in items:
		so.append(
			"items",
			{
				"item_code": row.get("item_code"),
				"qty": flt(row.get("qty") or 1),
				"rate": flt(row.get("rate")),
				"warehouse": profile.warehouse,
			},
		)
	so.insert()
	so.submit()

	layaway = frappe.get_doc(
		{
			"doctype": "POS Layaway",
			"customer": customer,
			"company": profile.company,
			"pos_profile": pos_profile,
			"sales_order": so.name,
			"grand_total": so.grand_total,
			"paid_amount": 0,
			"outstanding_amount": so.grand_total,
			"status": "Open",
		}
	)
	for row in so.items:
		layaway.append(
			"items",
			{"item_code": row.item_code, "item_name": row.item_name, "qty": row.qty, "rate": row.rate, "amount": row.amount},
		)
	layaway.insert()

	deposit = flt(deposit, 2)
	if deposit > 0:
		record_layaway_payment(layaway.name, deposit, mode_of_payment or _default_mode(profile))

	return get_layaway(layaway.name)


@frappe.whitelist()
def list_layaways(customer: str | None = None, pos_profile: str | None = None) -> list[dict]:
	require_till()
	filters = {"status": "Open"}
	if customer:
		filters["customer"] = customer
	if pos_profile:
		filters["pos_profile"] = pos_profile
	return frappe.get_all(
		"POS Layaway",
		filters=filters,
		fields=[
			"name",
			"customer",
			"customer_name",
			"sales_order",
			"grand_total",
			"paid_amount",
			"outstanding_amount",
			"status",
			"creation",
		],
		order_by="modified desc",
		limit=50,
	)


@frappe.whitelist()
def get_layaway(name: str) -> dict:
	require_till()
	doc = frappe.get_doc("POS Layaway", name)
	return doc.as_dict()


@frappe.whitelist(methods=["POST"])
def record_layaway_payment(name: str, amount, mode_of_payment: str) -> dict:
	require_till()
	doc = frappe.get_doc("POS Layaway", name)
	if doc.status != "Open":
		frappe.throw(_("This layaway is no longer open."))
	amount = flt(amount, 2)
	if amount <= 0:
		frappe.throw(_("Enter a deposit amount."))
	if amount - flt(doc.outstanding_amount) > 0.009:
		frappe.throw(_("The deposit is more than the layaway balance."))

	pe = _payment_entry(doc, amount, mode_of_payment)
	doc.paid_amount = flt(doc.paid_amount) + amount
	doc.outstanding_amount = flt(doc.grand_total) - flt(doc.paid_amount)
	doc.append(
		"payments",
		{
			"mode_of_payment": mode_of_payment,
			"amount": amount,
			"payment_entry": pe,
			"posting_date": today(),
		},
	)
	doc.save()
	return doc.as_dict()


@frappe.whitelist(methods=["POST"])
def complete_layaway(name: str, pos_opening_entry: str | None = None) -> dict:
	"""Turn a fully paid layaway into a POS Invoice and close the Sales Order."""
	require_till()
	doc = frappe.get_doc("POS Layaway", name)
	if doc.status != "Open":
		frappe.throw(_("This layaway is no longer open."))
	if flt(doc.outstanding_amount) > 0.009:
		frappe.throw(_("Take the remaining {0} before completing the layaway.").format(doc.outstanding_amount))

	from erpnext.selling.doctype.sales_order.sales_order import make_sales_invoice

	from retail_store.pos.invoice_mode import get_sale_doctype, mark_pos_sale

	invoice = make_sales_invoice(doc.sales_order)
	invoice.doctype = get_sale_doctype()
	invoice.pos_profile = doc.pos_profile
	mark_pos_sale(invoice, pos_opening_entry)
	if pos_opening_entry:
		invoice.posa_pos_opening_shift = None  # unused; kept so a missing custom field is harmless
	profile = frappe.get_cached_doc("POS Profile", doc.pos_profile)
	invoice.set_warehouse = profile.warehouse
	# The deposits already sit on the customer as advances. Record them as
	# payments on the POS Invoice so ERPNext treats the sale as paid.
	invoice.payments = []
	for row in doc.payments:
		invoice.append("payments", {"mode_of_payment": row.mode_of_payment, "amount": row.amount})
	invoice.insert()
	invoice.submit()

	doc.status = "Completed"
	doc.pos_invoice = invoice.name
	doc.save()
	return {"layaway": doc.name, "pos_invoice": invoice.name}


def _default_mode(profile) -> str:
	for row in profile.payments:
		if row.default:
			return row.mode_of_payment
	if profile.payments:
		return profile.payments[0].mode_of_payment
	frappe.throw(_("POS Profile {0} has no payment methods.").format(profile.name))


def _payment_entry(layaway, amount, mode_of_payment) -> str:
	from erpnext.accounts.doctype.payment_entry.payment_entry import get_payment_entry

	pe = get_payment_entry("Sales Order", layaway.sales_order, party_amount=amount)
	pe.mode_of_payment = mode_of_payment
	pe.reference_no = layaway.name
	pe.reference_date = today()
	pe.insert()
	pe.submit()
	return pe.name
