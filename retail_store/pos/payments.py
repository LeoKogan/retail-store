"""Payment remainder math for the web register Pay screen.

Kept free of frappe so the split / partial rules can be unit tested without a
site. Amounts are rounded to cents.
"""

from __future__ import annotations


def money(value) -> float:
	try:
		return round(float(value or 0), 2)
	except (TypeError, ValueError):
		return 0.0


def paid_total(payments: list[dict] | None) -> float:
	return money(sum(money(row.get("amount")) for row in (payments or [])))


def remaining(grand_total, payments: list[dict] | None) -> float:
	"""How much is still unpaid. Never negative: overpay is change, not a credit."""
	left = money(grand_total) - paid_total(payments)
	return money(left if left > 0 else 0)


def change_due(grand_total, payments: list[dict] | None) -> float:
	over = paid_total(payments) - money(grand_total)
	return money(over if over > 0 else 0)


def apply_tender(grand_total, payments: list[dict] | None, amount) -> dict:
	"""Preview one more tender against the current remaining balance.

	Returns the amount that should be recorded, the leftover, and change.
	A cash overpay is allowed; other modes should be capped by the caller.
	"""
	payments = list(payments or [])
	tender = money(amount)
	if tender < 0:
		tender = 0.0
	left_before = remaining(grand_total, payments)
	recorded = tender
	preview = payments + [{"amount": recorded}]
	return {
		"recorded": recorded,
		"remaining": remaining(grand_total, preview),
		"change": change_due(grand_total, preview),
		"left_before": left_before,
		"settled": remaining(grand_total, preview) == 0,
	}


def cap_non_cash(amount, left) -> float:
	"""Card, gift card and similar modes cannot take more than the balance."""
	return money(min(money(amount), money(left)))
