"""Layaway on the web register.

ERPNext has no layaway document. A layaway here is a submitted Sales Order
(standard: holds the items and the customer) plus a POS Layaway record that
tracks deposits taken at the till. Deposits are Payment Entries against the
customer. When the balance reaches zero the cashier completes the layaway:
a Sales Invoice is made from the Sales Order, and the deposits pay it.

Till roles have no rights on Sales Order or Payment Entry, so those are saved
for them here, after checking that they may use the register.
"""

from __future__ import annotations

import frappe
from frappe import _
from frappe.utils import flt, today

from retail_store.pos.access import check_profile, parse_json, require_till
from retail_store.pos.register import _build_invoice, _need_shift
from retail_store.pos.tenders import receive_cash
from retail_store.store_credit import is_walk_in_customer


@frappe.whitelist(methods=["POST"])
def create_layaway(pos_profile: str, customer: str, items=None, deposit=0, mode_of_payment: str | None = None) -> dict:
	require_till()
	_need_shift(pos_profile)
	if not customer or is_walk_in_customer(customer):
		frappe.throw(_("Add a customer before starting a layaway."))
	items = parse_json(items, [])
	if not items:
		frappe.throw(_("Add at least one item to the layaway."))
	if any(row.get("gift_card") for row in items):
		frappe.throw(_("A gift card has to be paid in full at the register. It can't go on account or on layaway."))

	profile = frappe.get_cached_doc("POS Profile", pos_profile)
	so = frappe.new_doc("Sales Order")
	so.customer = customer
	so.company = profile.company
	so.selling_price_list = profile.selling_price_list
	so.transaction_date = today()
	so.delivery_date = today()
	if profile.taxes_and_charges:
		so.taxes_and_charges = profile.taxes_and_charges
	# Priced and checked like a sale, so the discount limit holds here too.
	priced = _build_invoice({"pos_profile": pos_profile, "customer": customer, "items": items})
	for row in priced.items:
		so.append(
			"items",
			{
				"item_code": row.item_code,
				"qty": row.qty,
				"rate": row.rate,
				"warehouse": profile.warehouse,
			},
		)
	so.disable_rounded_total = 1
	so.flags.ignore_permissions = True
	so.set_missing_values()
	if so.taxes_and_charges and not so.taxes:
		so.append_taxes_from_master()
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
	doc = frappe.get_doc("POS Layaway", name, for_update=True)
	shift = _need_shift(doc.pos_profile)
	if doc.status != "Open":
		frappe.throw(_("This layaway is no longer open."))
	amount = flt(amount, 2)
	if amount <= 0:
		frappe.throw(_("Enter a deposit amount."))
	if amount - flt(doc.outstanding_amount) > 0.009:
		frappe.throw(_("The deposit is more than the layaway balance."))

	pe = receive_cash(doc.customer, doc.company, amount, mode_of_payment, shift.name)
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
def complete_layaway(name: str) -> dict:
	"""Hand over a fully paid layaway: a Sales Invoice, paid by the deposits."""
	require_till()
	doc = frappe.get_doc("POS Layaway", name, for_update=True)
	check_profile(doc.pos_profile)
	if doc.status != "Open":
		frappe.throw(_("This layaway is no longer open."))
	if flt(doc.outstanding_amount) > 0.009:
		frappe.throw(_("Take the remaining {0} before completing the layaway.").format(doc.outstanding_amount))

	from erpnext.selling.doctype.sales_order.sales_order import make_sales_invoice

	invoice = make_sales_invoice(doc.sales_order, ignore_permissions=True)
	invoice.is_pos = 0
	invoice.update_stock = 1
	invoice.set_warehouse = frappe.db.get_value("POS Profile", doc.pos_profile, "warehouse")
	# The deposits are already in the accounts as advances from the customer. Using them as
	# advances, not as payments of this sale, counts the money once.
	invoice.allocate_advances_automatically = 0
	invoice.disable_rounded_total = 1
	invoice.set("advances", [])
	for row in doc.payments:
		invoice.append(
			"advances",
			{
				"reference_type": "Payment Entry",
				"reference_name": row.payment_entry,
				"advance_amount": row.amount,
				"allocated_amount": row.amount,
				"ref_exchange_rate": 1,
			},
		)
	invoice.flags.ignore_permissions = True
	invoice.insert()
	if flt(invoice.outstanding_amount) > 0.009:
		frappe.throw(
			_("The deposits don't cover this layaway: {0} is still open.").format(invoice.outstanding_amount)
		)
	invoice.submit()

	doc.status = "Completed"
	doc.pos_invoice = invoice.name
	doc.save()
	return {"layaway": doc.name, "invoice": invoice.name}


def _default_mode(profile) -> str:
	for row in profile.payments:
		if row.default:
			return row.mode_of_payment
	if profile.payments:
		return profile.payments[0].mode_of_payment
	frappe.throw(_("POS Profile {0} has no payment methods.").format(profile.name))
