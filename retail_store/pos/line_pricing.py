"""Line prices and discounts for the web register, stored in standard ERPNext fields."""

import math

import frappe
from frappe import _
from frappe.utils import cint, flt


def number(value, label):
	try:
		if value is None or value == "":
			return 0.0
		result = float(value)
	except (TypeError, ValueError):
		frappe.throw(_("{0} must be a number.").format(label))
	if not math.isfinite(result):
		frappe.throw(_("{0} must be a number.").format(label))
	return result


def is_open_price(item_code, profile):
	from retail_store.pos.register import _item_price

	return _item_price(item_code, profile.selling_price_list) <= 0


def check_cart_discounts(data, profile):
	"""Mark what is below the list price, or more than the chosen promotion gives, as given by hand.

	The page says which discounts were typed in, and only those count for the role limit. A
	changed page could leave that out, so compare the cart with the price list and the promotion.
	"""
	from retail_store.pos.register import _item_price
	from retail_store.pos.register_discounts import _line_matches_rule, coupon_rule

	rule = None
	name = data.get("pricing_rule")
	if data.get("coupon_code"):
		name = coupon_rule(data["coupon_code"]) or name
	if name and frappe.db.exists("Pricing Rule", name):
		rule = frappe.get_cached_doc("Pricing Rule", name)

	for row in data.get("items") or []:
		if not row.get("item_code") or cint(row.get("line_edited")):
			continue
		percent = flt(row.get("discount_percentage"))
		if percent:
			if not rule or percent > flt(rule.discount_percentage) + 0.01 or not _line_matches_rule(rule, row["item_code"]):
				row["line_edited"] = 1
			continue
		catalog = flt(_item_price(row["item_code"], profile.selling_price_list), 2)
		if catalog > 0 and row.get("rate") not in (None, "") and flt(row["rate"]) < catalog - 0.001:
			row.update(line_edited=1, line_discount_type="$", discount_amount=flt(catalog - flt(row["rate"]), 2))
		elif catalog > 0:
			row["rate"] = catalog

	if (rule or data.get("coupon_code")) and not data.get("manual_whole_sale"):
		if flt(data.get("additional_discount_percentage")) > flt(rule and rule.discount_percentage) + 0.01 or flt(
			data.get("discount_amount")
		) > flt(rule and rule.discount_amount) + 0.01:
			data["manual_whole_sale"] = 1


def prepare_lines(doc, data, profile):
	"""Pair invoice rows with cart rows before ERPNext adds promotional free items."""
	from retail_store.pos.register import _item_price

	sources = [row for row in (data.get("items") or []) if row.get("item_code")]
	prepared = []
	prices = {}
	for item, row in zip(doc.items, sources):
		code = row.get("item_code")
		if flt(item.get("qty")) <= 0:
			continue
		edited = bool(cint(row.get("line_edited")))
		if code not in prices:
			prices[code] = _item_price(code, profile.selling_price_list)
		catalog = prices[code]
		open_price = catalog <= 0
		if not edited and not (open_price and flt(row.get("rate")) > 0):
			continue

		if open_price:
			base = number(row.get("rate"), _("Price"))
			if base < 0:
				frappe.throw(_("Price for {0} must be greater than 0.").format(code))
		else:
			base = catalog
		base = flt(base, 2)

		kind = row.get("line_discount_type") or "%"
		if kind == "$":
			amount = number(row.get("discount_amount"), _("Discount"))
			percent = 0.0
		elif kind == "%":
			percent = number(row.get("discount_percentage"), _("Discount"))
			amount = flt(base * percent / 100.0, 2)
		else:
			frappe.throw(_("Choose % or $ for the item discount."))

		if amount < 0 or percent < 0 or percent > 100 or amount > base + 0.001:
			frappe.throw(_("Discount for {0} cannot be negative or exceed its price.").format(code))
		amount = flt(amount, 2)
		rate = flt(base - amount, 2)
		prepared.append((item, {
			"price_list_rate": base,
			"rate_with_margin": base,
			"margin_type": None,
			"margin_rate_or_amount": 0,
			"discount_percentage": percent,
			"discount_amount": amount,
			"rate": rate,
		}))
	return prepared


def apply_lines(prepared):
	for item, values in prepared:
		typed = values
		current_percent = flt(item.get("discount_percentage"))
		# A pricing rule that gives a larger discount on this line remains in effect.
		if not item.get("retail_gift_card") and item.get("pricing_rules") and item.get("pricing_rules") not in ("[]", ""):
			list_rate = flt(values["price_list_rate"])
			current_rate = flt(item.get("rate"))
			if current_percent and current_rate < values["rate"] and current_rate >= 0:
				values = dict(values)
				values["discount_percentage"] = current_percent
				values["discount_amount"] = flt(list_rate - current_rate, 2)
				values["rate"] = current_rate
		for key, value in values.items():
			item.set(key, value)
		flags = getattr(item, "flags", None)
		if flags is not None:
			flags.retail_price_by_hand = values is typed
		if values["rate"] == 0 and flags is not None:
			flags.keep_zero_rate = True


def require_item_prices(doc, profile=None):
	for item in doc.get("items") or []:
		if flt(item.get("qty")) < 0 or cint(item.get("is_free_item")):
			continue
		if flt(item.get("rate")) <= 0:
			frappe.throw(
				_("Enter a price greater than 0 for {0} before taking payment.").format(
					item.get("item_name") or item.get("item_code")
				)
			)


def restore_line_prices(doc, method=None):
	"""Keep the register's line prices if saving the invoice refills item details."""
	flags = getattr(doc, "flags", None)
	prepared = flags.get("retail_line_prices") if flags is not None else None
	if not prepared or cint(doc.get("is_return")):
		return
	apply_lines([
		(item, values) for item, values in prepared
		if any(item is row for row in (doc.get("items") or []))
	])
	from retail_store.pos.manual_sale_discount import apply_manual_sale_discount

	if flags is not None:
		flags.retail_manual_sale_spread = None
	apply_manual_sale_discount(doc)


def write_line_discount_log(doc, data, prepared):
	"""Record manual line discounts in the existing invoice discount log."""
	import json

	from retail_store.pos.register_discounts import _append_log, parse_log

	meta = getattr(doc, "meta", None)
	if not meta or not meta.has_field("retail_discount_log"):
		return
	sources = [row for row in (data.get("items") or []) if row.get("item_code")]
	previous = parse_log(doc.get("retail_discount_log"))
	log = [entry for entry in previous if entry.get("source") != "manual_line"]
	entries = []
	for index, (item, row) in enumerate(zip(doc.items or [], sources), start=1):
		if flt(item.get("qty")) <= 0 or cint(item.get("is_free_item")):
			continue
		edited = bool(cint(row.get("line_edited")))
		values = next((v for line, v in prepared if line is item), None)
		if values is not None:
			percent = flt(values["discount_percentage"])
			per_unit = flt(values["discount_amount"])
		elif not edited:
			# An unedited line discount came from a Pricing Rule, not the cashier.
			continue
		else:
			percent = per_unit = 0.0
		if per_unit <= 0:
			continue

		# The frontend records who applied the discount when it was entered,
		# so retrieving a parked sale does not reassign it to another cashier.
		user = frappe.session.user
		applied_by = row.get("line_discount_applied_by")
		if isinstance(applied_by, str) and applied_by and applied_by != user:
			if frappe.db.exists("User", applied_by):
				user = applied_by

		kind = "$" if row.get("line_discount_type") == "$" else "%"
		description = "{0:g}%".format(percent) if kind == "%" else "{}{:.2f}".format("$", per_unit)
		entry = _append_log(
			[],
			source="manual_line",
			item_code=row.get("item_code"),
			idx=index,
			discount_type=kind,
			percent=percent or None,
			amount=flt(per_unit, 2),
			qty=flt(item.get("qty")),
			discount_amount=flt(per_unit * flt(item.get("qty")), 2),
			title="{0}: {1}".format(item.get("item_name") or row.get("item_code"), description),
		)[0]
		entry["user"] = user
		old = next((
			e for e in previous
			if e.get("source") == "manual_line"
			and all(e.get(k) == entry.get(k) for k in ("item_code", "idx", "discount_type", "percent", "amount", "user"))
		), None)
		if old and old.get("applied_at"):
			entry["applied_at"] = old["applied_at"]
		entries.append(entry)

	if not entries and len(log) == len(previous):
		return
	doc.retail_discount_log = json.dumps(log + entries) if (log or entries) else None
	if meta.has_field("retail_discount_applied_by") and entries:
		if not doc.get("retail_discount_applied_by"):
			doc.retail_discount_applied_by = entries[-1]["user"]
