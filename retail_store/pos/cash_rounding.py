"""Canadian cash rounding to 5 cents, for the web register only.

The part of a sale that is paid in cash is collected to the nearest nickel. The cents in between go on
the invoice as ERPNext's own write-off, to the company's Round Off Account. The invoice
total, and so tax, sales goals and consignor credit, stays at the cent.

The desk till doesn't use this. Without a Round Off Account, cash is collected to the cent.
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


def rounding_preview(amount, company, currency: str | None = "CAD") -> dict:
	"""What to collect in cash for an amount."""
	amount = _flt(amount, 2)
	cash_due = round_cash_amount(amount, currency) if get_round_off_account(company) else amount
	adjustment = _flt(cash_due - amount, 2)
	return {
		"grand_total": amount,
		"cash_due": cash_due,
		"rounding_adjustment": adjustment,
		"direction": "down" if adjustment < 0 else "up" if adjustment > 0 else None,
		"currency": currency,
	}


def apply_cash_rounding(doc) -> None:
	"""Write off the cents of the part that is paid in cash."""
	from retail_store.pos.tenders import is_drawer_cash

	doc.write_off_amount = 0
	doc.flags.keep_change_amount = False
	payments = [p for p in (doc.get("payments") or []) if _flt(p.amount)]
	other = [p for p in payments if not is_drawer_cash(p.mode_of_payment)]
	if len(other) == len(payments):
		return
	in_cash = _flt(_flt(doc.grand_total) - sum(_flt(p.amount) for p in other))
	preview = rounding_preview(in_cash, doc.company, doc.currency)
	difference = -preview["rounding_adjustment"]
	if not difference:
		return
	import frappe

	# ERPNext works out the change from the total before rounding, so give it the right one.
	given = sum(_flt(p.amount) for p in payments if p not in other)
	doc.change_amount = doc.base_change_amount = max(_flt(given - preview["cash_due"]), 0)
	doc.flags.keep_change_amount = True

	doc.write_off_amount = difference
	doc.write_off_account = get_round_off_account(doc.company)
	doc.write_off_cost_center = frappe.get_cached_value(
		"Company", doc.company, "round_off_cost_center"
	) or frappe.get_cached_value("Company", doc.company, "cost_center")


def get_round_off_account(company):
	import frappe

	return frappe.get_cached_value("Company", company, "round_off_account")
