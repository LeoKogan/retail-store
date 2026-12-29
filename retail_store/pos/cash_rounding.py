"""Canadian cash nickel rounding, using ERPNext's rounded total fields.

Card and other modes stay at the cent. Cash cannot make pennies, so a cash
tender that settles the sale uses ERPNext's rounded_total / rounding_adjustment
and the Company's round-off account.

The site currently turns on Disable Rounded Total so CAD invoices are not
rounded to a whole dollar. Cash rounding is applied only when the settling
tender is cash, after ERPNext has calculated grand_total.
"""

from __future__ import annotations

CASH_FRACTION = {"CAD": 0.05}


def _flt(value, precision=2) -> float:
	try:
		return round(float(value or 0), precision)
	except (TypeError, ValueError):
		return 0.0


def cash_fraction(currency: str | None) -> float:
	"""Smallest cash unit. CAD cash is a nickel; otherwise ERPNext's currency fraction."""
	currency = currency or "CAD"
	if currency in CASH_FRACTION:
		return CASH_FRACTION[currency]
	try:
		import frappe

		fraction = _flt(frappe.db.get_value("Currency", currency, "smallest_currency_fraction_value"), 4)
		return fraction or 0.01
	except Exception:
		return 0.01


def round_cash_amount(amount, currency: str | None = "CAD") -> float:
	"""Nearest cash unit. Half-units follow round-half-even, same as Frappe rounded()."""
	fraction = cash_fraction(currency)
	amount = _flt(amount, 4)
	if fraction <= 0:
		return _flt(amount, 2)
	units = round(amount / fraction)  # Python 3 round is half-even, like Frappe
	return _flt(units * fraction, 2)


def rounding_preview(grand_total, currency: str | None = "CAD") -> dict:
	import frappe
	from frappe.utils import cint

	grand_total = _flt(grand_total, 2)
	cash_due = round_cash_amount(grand_total, currency)
	adjustment = _flt(cash_due - grand_total, 2)
	direction = None
	if adjustment < 0:
		direction = "down"
	elif adjustment > 0:
		direction = "up"
	return {
		"grand_total": grand_total,
		"cash_due": cash_due,
		"rounding_adjustment": adjustment,
		"direction": direction,
		"currency": currency,
		"disable_rounded_total": cint(
			frappe.db.get_single_value("Global Defaults", "disable_rounded_total")
			or frappe.db.get_default("disable_rounded_total")
		),
	}


def apply_cash_rounding(doc) -> None:
	"""Set ERPNext rounded_total fields when this POS sale is settled in cash."""
	if not _settled_in_cash(doc):
		return
	import frappe

	preview = rounding_preview(doc.grand_total, doc.currency)
	doc.rounded_total = preview["cash_due"]
	doc.base_rounded_total = preview["cash_due"]
	doc.rounding_adjustment = preview["rounding_adjustment"]
	doc.base_rounding_adjustment = preview["rounding_adjustment"]
	if not doc.get("rounding_adjustment"):
		return
	account = frappe.get_cached_value("Company", doc.company, "round_off_account")
	if not account:
		frappe.throw(
			frappe._("Set a Round Off Account on Company {0} so cash nickel rounding can post.").format(
				doc.company
			)
		)


def restore_cash_rounding(doc, method=None) -> None:
	"""validate hook: ERPNext clears rounding when Disable Rounded Total is on."""
	from frappe.utils import cint

	if doc.doctype not in ("POS Invoice", "Sales Invoice"):
		return
	if not cint(doc.get("is_pos")) and doc.doctype != "POS Invoice":
		return
	apply_cash_rounding(doc)


def _settled_in_cash(doc) -> bool:
	import frappe

	payments = [p for p in (doc.get("payments") or []) if _flt(p.amount)]
	if not payments:
		return False
	# Only round when every tender that pays the sale is drawer cash.
	for row in payments:
		mode_type = frappe.db.get_value("Mode of Payment", row.mode_of_payment, "type")
		name = (row.mode_of_payment or "").lower()
		if mode_type != "Cash" or "rounding" in name:
			return False
	return True


def _patch_set_rounded_total():
	"""Keep nickel rounding while ERPNext recalculates totals.

	Global Defaults disables rounded totals, which otherwise clears the cash
	nickel adjustment before POS full-payment validation.
	"""
	from erpnext.controllers.taxes_and_totals import calculate_taxes_and_totals

	if getattr(calculate_taxes_and_totals.set_rounded_total, "_retail_cash_rounding", False):
		return
	original = calculate_taxes_and_totals.set_rounded_total

	def set_rounded_total(self):
		doc = self.doc
		if doc.doctype in ("Sales Invoice", "POS Invoice") and (doc.get("is_pos") or doc.doctype == "POS Invoice"):
			if _settled_in_cash(doc):
				preview = rounding_preview(doc.grand_total, doc.currency)
				if preview["rounding_adjustment"]:
					doc.rounded_total = preview["cash_due"]
					doc.base_rounded_total = preview["cash_due"]
					doc.rounding_adjustment = preview["rounding_adjustment"]
					doc.base_rounding_adjustment = preview["rounding_adjustment"]
					return
		return original(self)

	set_rounded_total._retail_cash_rounding = True
	calculate_taxes_and_totals.set_rounded_total = set_rounded_total


_patch_set_rounded_total()
