
"""Manual whole-sale discount that can sit beside a non-coupon transaction promotion.

The promotion stays in ERPNext's additional_discount_percentage / discount_amount.
The manual whole-sale discount is stored in retail_manual_discount_percentage or
retail_manual_discount_amount and applied to each line's standard discount fields.
"""

import frappe
from frappe.utils import cint, flt


def transaction_promotion_uses_additional_discount(data: dict) -> bool:
	return bool(data.get("pricing_rule")) and not data.get("coupon_code")


def manual_sale_values(data: dict) -> tuple[float, float]:
	return flt(data.get("manual_sale_discount_percentage")), flt(data.get("manual_sale_discount_amount"))


def store_manual_sale_discount(doc, data: dict) -> None:
	percent, amount = manual_sale_values(data)
	if doc.meta.has_field("retail_manual_discount_percentage"):
		doc.retail_manual_discount_percentage = percent
	if doc.meta.has_field("retail_manual_discount_amount"):
		doc.retail_manual_discount_amount = amount


def apply_manual_sale_discount(doc, data: dict | None = None) -> None:
	"""Spread the manual whole-sale discount over the lines, after promotions."""
	flags = getattr(doc, "flags", None)
	if data is None and flags is not None:
		data = flags.get("retail_cart")
	if data is None:
		data = {
			"manual_sale_discount_percentage": doc.get("retail_manual_discount_percentage"),
			"manual_sale_discount_amount": doc.get("retail_manual_discount_amount"),
		}
	percent, amount = manual_sale_values(data)
	if not percent and not amount:
		percent = flt(doc.get("retail_manual_discount_percentage"))
		amount = flt(doc.get("retail_manual_discount_amount"))
	if not percent and not amount:
		return
	if cint(doc.get("is_return")):
		return
	if flags is not None and flags.get("retail_manual_sale_spread"):
		return

	store_manual_sale_discount(doc, {
		"manual_sale_discount_percentage": percent,
		"manual_sale_discount_amount": amount,
	})

	lines = [
		item for item in (doc.get("items") or [])
		if flt(item.get("qty")) > 0 and not cint(item.get("is_free_item")) and flt(item.get("price_list_rate")) > 0
	]
	base = sum(flt(item.get("rate")) * flt(item.get("qty")) for item in lines)
	for item in lines:
		list_rate = flt(item.get("price_list_rate"))
		rate = flt(item.get("rate"))
		if percent:
			new_rate = flt(rate * (1 - percent / 100.0), 2)
		else:
			share = (rate * flt(item.get("qty"))) / base if base else 0
			new_rate = flt(rate - (amount * share / flt(item.get("qty"))), 2)
		if new_rate < 0:
			new_rate = 0
		discount_amount = flt(list_rate - new_rate, 2)
		item.discount_amount = discount_amount
		item.discount_percentage = flt(discount_amount / list_rate * 100.0, 6) if list_rate else 0
		item.rate = new_rate
	doc.calculate_taxes_and_totals()
	if flags is not None:
		flags.retail_manual_sale_spread = percent or amount
