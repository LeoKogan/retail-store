"""Loyalty points are earned on the PRE-TAX amount of a sale.

Customers earn loyalty points on the purchase amount *before* tax.

Why a hook is needed
--------------------
Standard ERPNext (v16) has no setting for this: Sales Invoice.make_loyalty_point_entry()
(inherited unchanged by POS Invoice) always computes
    eligible = grand_total - loyalty_amount - grand_total_of_returns
i.e. the TAX-INCLUSIVE total, so a 5% program would pay 5.25% of the net on GST sales.

How it works
------------
We do not copy or replace core code. Core still decides *whether* to create an
earn entry (loyalty program set, program dates valid, not consolidated, not
dont_create_loyalty_points, ...) and creates the Loyalty Point Entry. Just before
that entry is inserted (doc_events -> Loyalty Point Entry.before_insert) we
recompute purchase_amount and loyalty_points from the pre-tax amount.
One hook therefore covers Sales Invoice, POS Invoice (which inherits the core
method), returns (core deletes + recreates the original invoice's entry on every
return submit/cancel, so this hook runs again) and consolidated invoices
(core skips them; the POS Invoices already earned the points).

Formula
-------
    pre_tax   = grand_total - total_taxes_and_charges - gift cards sold
    eligible  = pre_tax * (1 - loyalty_amount / grand_total)    # points-paid part earns nothing
              - sum(pre_tax of submitted returns against the invoice)
    points    = floor(eligible / collection_factor)

Collection factor (0.2 -> 5 points per $1) and conversion factor (1 point = 1 cent)
are untouched, so redemption value is unchanged.
"""

import math
from decimal import Decimal

import frappe
from frappe.utils import flt

EARNING_DOCTYPES = ("Sales Invoice", "POS Invoice")


def earn_on_pre_tax_amount(doc, method=None):
	"""doc_events hook: Loyalty Point Entry.before_insert. Re-base an earn entry on pre-tax."""
	# Only entries that core created for an invoice and that EARN points.
	# Skipped: redemptions (redeem_against / negative points), manual/discretionary
	# entries and migration opening balances (no invoice).
	if doc.invoice_type not in EARNING_DOCTYPES or not doc.invoice:
		return
	if doc.redeem_against or flt(doc.loyalty_points) <= 0:
		return

	inv = frappe.db.get_value(
		doc.invoice_type,
		doc.invoice,
		["grand_total", "total_taxes_and_charges", "loyalty_amount"],
		as_dict=True,
	)
	if not inv or not flt(inv.grand_total):
		return

	pre_tax = flt(inv.grand_total) - flt(inv.total_taxes_and_charges)
	# Part of the bill paid with points earns nothing; its pre-tax share is pro-rata.
	pre_tax -= _gift_cards(doc.invoice_type, [doc.invoice])
	eligible = pre_tax * (1 - flt(inv.loyalty_amount) / flt(inv.grand_total))
	eligible -= _returned_pre_tax(doc.invoice_type, doc.invoice)

	collection_factor = (
		frappe.db.get_value(
			"Loyalty Program Collection",
			{"parent": doc.loyalty_program, "tier_name": doc.loyalty_program_tier},
			"collection_factor",
		)
		or 1.0
	)

	doc.purchase_amount = flt(eligible, doc.precision("purchase_amount"))
	doc.loyalty_points = _points(eligible, collection_factor)


def _returned_pre_tax(doctype, name):
	"""Pre-tax value of all submitted returns against this invoice (positive number)."""
	rows = frappe.get_all(
		doctype,
		filters={"docstatus": 1, "is_return": 1, "return_against": name},
		fields=["name", "grand_total", "total_taxes_and_charges"],
	)
	returned = sum(flt(r.grand_total) - flt(r.total_taxes_and_charges) for r in rows)
	return abs(returned - _gift_cards(doctype, [r.name for r in rows]))


def _gift_cards(doctype, names):
	"""Buying a gift card earns nothing. What it buys later does."""
	if doctype != "Sales Invoice":
		return 0
	from retail_store.pos.gift_card_sales import gift_card_amounts

	return sum(gift_card_amounts(names, doctype).values())


def _points(eligible, collection_factor):
	"""Whole points, rounded down. Decimal avoids float glitches such as
	12.60 / 0.2 = 62.999... which core's cint() would truncate to 62."""
	if eligible <= 0:
		return 0
	ratio = Decimal(str(round(eligible, 6))) / Decimal(str(collection_factor))
	return int(math.floor(ratio))


@frappe.whitelist(methods=["POST"])
def set_loyalty_program(customer: str, loyalty_program: str) -> None:
	"""Replaces ERPNext's method of the same name (override_whitelisted_methods in hooks.py).

	The POS screen calls it twice at the same moment for every customer with a loyalty
	program, and each call saves the Customer. The second save then fails, and the
	cashier sees "Customer has been modified after you have opened it". Here the second
	call waits for the first, finds the program already set and saves nothing.
	"""
	current = frappe.db.get_value("Customer", customer, "loyalty_program", for_update=True)
	if current == loyalty_program:
		return

	from erpnext.accounts.doctype.sales_invoice.sales_invoice import set_loyalty_program as standard

	standard(customer, loyalty_program)
