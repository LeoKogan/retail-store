"""Role-based discount limits on the till.

Leonardo's rule: employees can discount up to 25%, store managers up to 50%.
The limits live in Retail Store Settings (max_discount_employee, max_discount_manager).

ERPNext only has an on/off switch per POS Profile ("Allow User to Edit Discount" /
"Allow User to Edit Rate"), which is why the till said "Editing Discount is not
allowed as per POS Profile settings". The patch turns those switches on for every
POS Profile, and this check enforces the limit of the person signed in instead.

What counts as a discount, per line:
* the line discount %, and a rate typed in by hand below the price list rate.
  ERPNext stores both in the line's rate, so rate vs price_list_rate covers both.
* the invoice-level additional discount, which ERPNext spreads over the lines as
  distributed_discount_amount. Its share of the line is taken off the rate.
So a line discount and an invoice discount can't be stacked past the limit.

Only POS documents are checked (POS Invoice, or Sales Invoice with is_pos = 1).
Returns and backfilled sales are skipped.
"""

import frappe
from frappe import _
from frappe.utils import cint, flt

MANAGER_ROLES = ("Store Manager", "Sales Store Manager")
EXEMPT_ROLES = ("System Manager",)

DEFAULT_EMPLOYEE_LIMIT = 25
DEFAULT_MANAGER_LIMIT = 50

# Rounding of rates and of the spread discount can move a percentage by a hair.
TOLERANCE = 0.01


def discount_is_subject_to_role_limit(source="manual"):
	"""Promotions are exempt when Retail Store Settings says so (the default)."""
	if source == "promotion" and promotions_ignore_discount_limit():
		return False
	return True


def promotions_ignore_discount_limit():
	"""Default on when the setting has never been saved."""
	if not (getattr(getattr(frappe, "get_meta", lambda *_: None)("Retail Store Settings"), "has_field", lambda *_: False))("promotions_ignore_discount_limit"):
		return True
	value = saved_limit("promotions_ignore_discount_limit")
	if value is None:
		return True
	return bool(cint(value))


def manager_can_give_larger_discount(user=None):
	"""Whether someone with a higher manual limit can approve a larger discount."""
	user = user or frappe.session.user
	if get_discount_limit(user) is None:
		return False
	return True


def discount_limit_message(limit, source="manual"):
	"""Refusal text for a manual discount over the cashier's limit."""
	text = _("Max discount for your role is {0}%.").format(_fmt(limit))
	if manager_can_give_larger_discount():
		text += " " + _("A manager is needed for a larger discount.")
	return text


def _role_rows():
	if not (getattr(getattr(frappe, "get_meta", lambda *_: None)("Retail Store Settings"), "has_field", lambda *_: False))("discount_limits_by_role"):
		return []
	try:
		return frappe.get_all(
			"Discount Limit Role",
			filters={"parent": "Retail Store Settings", "parenttype": "Retail Store Settings"},
			fields=["role", "max_manual_discount", "unlimited"],
			limit_page_length=0,
		)
	except Exception:
		return []


def _row_limit(row):
	"""None means unlimited. A blank max is unlimited. 0 is a 0% limit unless Unlimited is checked."""
	if cint(row.get("unlimited")):
		return None
	value = row.get("max_manual_discount")
	if value in (None, ""):
		return None
	return flt(value)


def get_discount_limit(user=None):
	"""Most generous manual-discount limit among the user's roles. None means no limit."""
	user = user or frappe.session.user
	if user == "Administrator":
		return None

	roles = set(frappe.get_roles(user))
	if roles.intersection(EXEMPT_ROLES):
		return None

	rows = _role_rows()
	matched = [row for row in rows if row.get("role") in roles]
	if matched:
		limits = [_row_limit(row) for row in matched]
		if any(limit is None for limit in limits):
			return None
		return max(limits)

	# Before the role table is seeded, Store Manager stays unlimited.
	if not rows and "Store Manager" in roles:
		return None

	if (getattr(getattr(frappe, "get_meta", lambda *_: None)("Retail Store Settings"), "has_field", lambda *_: False))("default_manual_discount_limit"):
		saved = saved_limit("default_manual_discount_limit")
		if saved is not None:
			return flt(saved)
	return _setting("max_discount_employee", DEFAULT_EMPLOYEE_LIMIT)


def _setting(fieldname, default):
	"""A limit from Retail Store Settings. Only an empty value falls back to the default; 0 is kept."""
	if not (getattr(getattr(frappe, "get_meta", lambda *_: None)("Retail Store Settings"), "has_field", lambda *_: False))(fieldname):
		return default
	value = saved_limit(fieldname)
	return default if value is None else flt(value)



def saved_limit(fieldname):
	"""The limit as saved, or None if nobody saved one.

	frappe.db.get_single_value can't tell the two apart: it returns 0.0 for a Percent
	field that was never saved, which would refuse every discount.
	"""
	rows = frappe.db.get_values(
		"Singles", {"doctype": "Retail Store Settings", "field": fieldname}, "value", order_by=None
	)
	value = rows[0][0] if rows else None
	return None if value in (None, "") else value


def is_pos_document(doc):
	return doc.doctype == "POS Invoice" or bool(cint(doc.get("is_pos")))


def invoice_discount_share(doc):
	"""Fraction (0..1) of the invoice taken off by the additional discount, as a fallback
	when the per-line distributed amounts aren't there."""
	pct = flt(doc.get("additional_discount_percentage"))
	if pct:
		return pct / 100.0
	amount = flt(doc.get("discount_amount"))
	if not amount:
		return 0.0
	# grand_total is after the additional discount; add it back to get the total before it.
	if doc.get("apply_discount_on") == "Net Total":
		after = flt(doc.get("net_total"))
	else:
		after = flt(doc.get("grand_total"))
	before = after + amount
	return amount / before if before else 0.0


def line_discount_percent(item, doc, fallback_share=0.0):
	"""How far below its price list rate a line ends up, in percent. None if it can't be measured."""
	price = flt(item.get("price_list_rate"))
	if price <= 0:
		return None

	rate = flt(item.get("rate"))
	distributed = flt(item.get("distributed_discount_amount"))
	if distributed:
		before = flt(item.get("net_amount")) + distributed
		share = distributed / before if before else 0.0
	else:
		share = fallback_share
	final_rate = rate * (1 - share)

	return (price - final_rate) / price * 100.0


def sale_discount_percent(doc):
	"""Total line and invoice discounts as a percentage of the pre-discount subtotal."""
	items = doc.get("items") or []
	has_distributed = any(flt(item.get("distributed_discount_amount")) for item in items)
	fallback_share = 0.0 if has_distributed else invoice_discount_share(doc)
	base_total = 0.0
	final_total = 0.0
	for item in items:
		qty = flt(item.get("qty"))
		if qty <= 0:
			continue
		rate = flt(item.get("rate"))
		price = flt(item.get("price_list_rate")) or rate
		percent = line_discount_percent(item, doc, fallback_share)
		if not flt(item.get("price_list_rate")):
			percent = (1 - rate / price * (1 - fallback_share)) * 100 if price else 0
		base_total += price * qty
		final_total += price * qty * (1 - flt(percent) / 100.0)
	return (base_total - final_total) / base_total * 100.0 if base_total else 0.0


def _validate_total(doc, limit, source):
	percent = sale_discount_percent(doc)
	if percent > limit + TOLERANCE:
		frappe.throw(
			discount_limit_message(limit, source)
			+ "<br>"
			+ _("The total discount on this sale is {0}%.").format(_fmt(percent)),
			title=_("Discount too high"),
		)


def has_manual_line_discount(doc):
	return any(
		flt(item.get("discount_percentage")) or flt(item.get("discount_amount"))
		for item in (doc.get("items") or [])
	)



def _parse_log(raw):
	import json
	if not raw:
		return []
	if isinstance(raw, list):
		return raw
	try:
		return json.loads(raw)
	except Exception:
		return []


def _log_entries(doc):
	parse_log = _parse_log

	flags = getattr(doc, "flags", None)
	cart = flags.get("retail_cart") if flags else None
	if cart and cart.get("discount_log"):
		return parse_log(cart.get("discount_log")), cart
	return parse_log(doc.get("retail_discount_log")), cart


def _manual_line_percent(item, row, values):
	list_rate = flt(item.get("price_list_rate"))
	if values is not None:
		percent = flt(values.get("discount_percentage"))
		amount = flt(values.get("discount_amount"))
		if percent:
			return percent
		if list_rate and amount:
			return amount / list_rate * 100.0
		return 0.0
	if not row or not cint(row.get("line_edited")):
		return 0.0
	if (row.get("line_discount_type") or "%") == "$":
		amount = flt(row.get("discount_amount"))
		return amount / list_rate * 100.0 if list_rate else 0.0
	return flt(row.get("discount_percentage"))


def _rule_discount_percent(item):
	"""Promotion percent stored on the line's Pricing Rules, if it can be read."""
	import json

	raw = item.get("pricing_rules")
	if not raw or raw in ("[]", ""):
		return 0.0
	try:
		names = json.loads(raw) if isinstance(raw, str) else list(raw)
	except Exception:
		return 0.0
	best = 0.0
	for name in names or []:
		try:
			percent = flt(frappe.db.get_value("Pricing Rule", name, "discount_percentage"))
		except Exception:
			percent = 0.0
		if percent > best:
			best = percent
	return best


def _line_is_manual(item, row, log):
	if row is not None:
		return bool(cint(row.get("line_edited")))
	idx = cint(item.get("idx"))
	if any(entry.get("source") == "manual_line" and cint(entry.get("idx")) == idx for entry in log):
		return True
	if item.get("pricing_rules") and item.get("pricing_rules") not in ("[]", ""):
		return False
	list_rate = flt(item.get("price_list_rate"))
	rate = flt(item.get("rate"))
	return list_rate > 0 and rate < list_rate - 0.0001


def manual_line_discounts(doc):
	"""Manual discount percent of each line, measured from the price after promotions.

	manual % = (price after promotions - final net) / price after promotions.
	A price typed below list counts as manual. Free items and returns are skipped.
	"""
	log, cart = _log_entries(doc)
	sources = [row for row in ((cart or {}).get("items") or []) if row.get("item_code")] if cart is not None else []
	invoice_manual = _invoice_discount_is_manual(doc, log, cart)
	results = []
	items = list(doc.get("items") or [])
	source_index = 0
	for item in items:
		row = None
		if cart is not None and source_index < len(sources) and sources[source_index].get("item_code") == item.get("item_code"):
			row = sources[source_index]
			source_index += 1
		elif cart is not None and source_index < len(sources):
			row = sources[source_index]
			source_index += 1
		qty = flt(item.get("qty"))
		if qty <= 0 or cint(item.get("is_free_item")):
			continue
		list_rate = flt(item.get("price_list_rate"))
		if list_rate <= 0:
			continue
		rate = flt(item.get("rate"))
		net_rate = item.get("net_rate")
		if net_rate in (None, ""):
			net_amount = item.get("net_amount")
			net_rate = flt(net_amount) / qty if net_amount not in (None, "") else rate
		else:
			net_rate = flt(net_rate)

		manual_line = _line_is_manual(item, row, log)
		has_rule = bool(item.get("pricing_rules") and item.get("pricing_rules") not in ("[]", ""))
		promo_line_rate = rate
		if manual_line:
			promo_percent = _rule_discount_percent(item)
			promo_line_rate = flt(list_rate * (1 - promo_percent / 100.0), 6) if promo_percent else list_rate
			requested = None
			if row is not None and cint(row.get("line_edited")):
				if (row.get("line_discount_type") or "%") == "$":
					requested = flt(list_rate) - flt(row.get("discount_amount"))
				else:
					requested = flt(list_rate) * (1 - flt(row.get("discount_percentage")) / 100.0)
				if row.get("rate") not in (None, "") and flt(row.get("rate")) > 0 and not flt(row.get("discount_percentage")) and not flt(row.get("discount_amount")):
					requested = flt(row.get("rate"))
			# If the promotion gave a bigger discount than the cashier typed, the line price is the promotion.
			if has_rule and requested is not None and rate + 0.001 < requested:
				manual_line = False
				promo_line_rate = rate
			elif has_rule and requested is not None and rate + 0.001 >= requested and promo_percent:
				promo_line_rate = flt(list_rate * (1 - promo_percent / 100.0), 6)
		else:
			promo_line_rate = rate if rate > 0 else list_rate

		# Invoice-level promotion reduces the price after promotions.
		distributed = flt(item.get("distributed_discount_amount"))
		if distributed and qty:
			invoice_share_per_unit = distributed / qty
		elif net_rate < rate - 0.0001:
			invoice_share_per_unit = rate - net_rate
		else:
			invoice_share_per_unit = rate * invoice_discount_share(doc)
			net_rate = rate - invoice_share_per_unit
		promo_after_line = promo_line_rate
		if not invoice_manual and invoice_share_per_unit:
			# The distributed invoice discount is promotional.
			promo_after_line = max(0.0, promo_line_rate - invoice_share_per_unit) if manual_line else net_rate
			if not manual_line:
				promo_after_line = net_rate if net_rate > 0 else promo_line_rate

		final_net = net_rate
		spread_pct = flt(doc.get("retail_manual_discount_percentage"))
		spread_amt = flt(doc.get("retail_manual_discount_amount"))
		if cart is not None:
			spread_pct = flt(cart.get("manual_sale_discount_percentage")) or spread_pct
			spread_amt = flt(cart.get("manual_sale_discount_amount")) or spread_amt
		if spread_pct or spread_amt:
			if spread_pct and spread_pct < 100:
				rate_before = rate / (1 - spread_pct / 100.0)
			elif spread_amt:
				after_total = sum(flt(row.get("rate")) * flt(row.get("qty")) for row in items if flt(row.get("qty")) > 0)
				before_total = after_total + spread_amt
				rate_before = rate * before_total / after_total if after_total else rate
			else:
				rate_before = rate
			if manual_line:
				promo_base = promo_line_rate
			else:
				promo_base = rate_before
			if not invoice_manual and invoice_share_per_unit and rate:
				promo_base = promo_base * (net_rate / rate) if rate else promo_base
			# final net relative to the price before the manual whole-sale spread
			final_before_invoice = rate
			if rate_before:
				final_net = net_rate
			promo_after_line = promo_base
			if not manual_line and not spread_pct and not spread_amt:
				pass
		if promo_after_line <= 0:
			manual_pct = 0.0
		else:
			manual_pct = (promo_after_line - final_net) / promo_after_line * 100.0
		if not manual_line and not invoice_manual and not (spread_pct or spread_amt):
			manual_pct = 0.0
		manual_pct = max(0.0, manual_pct)
		results.append({
			"idx": item.get("idx"),
			"item_code": item.get("item_code"),
			"percent": manual_pct,
		})
	return results


def _invoice_discount_is_manual(doc, log, cart):
	if cart is not None:
		spread = flt(cart.get("manual_sale_discount_percentage")) or flt(cart.get("manual_sale_discount_amount"))
		if spread and cart.get("pricing_rule") and not cart.get("coupon_code"):
			return False
		if spread and cart.get("coupon_code") and not (
			flt(cart.get("additional_discount_percentage")) or flt(cart.get("discount_amount"))
		):
			return False  # the typed discount is on the lines, the coupon's on the invoice
		if cart.get("manual_whole_sale") and not spread:
			return True
		if any(entry.get("source") == "manual" for entry in log):
			return True
		if cart.get("coupon_code") or cart.get("pricing_rule"):
			return False
		return bool(flt(cart.get("additional_discount_percentage")) or flt(cart.get("discount_amount")))
	if any(entry.get("source") == "manual" for entry in log):
		return True
	if doc.get("coupon_code") or doc.get("retail_pricing_rule"):
		return False
	return bool(flt(doc.get("additional_discount_percentage")) or flt(doc.get("discount_amount")))


def validate_invoice(doc, method=None, force=False):
	"""doc_events validate on POS Invoice and Sales Invoice."""
	if not force and not is_pos_document(doc):
		return
	if cint(doc.get("is_return")):
		return
	# The marker only exists on Sales Invoice, and only where the backfill fields are installed.
	if doc.get("is_backfilled_sale"):
		return

	limit = get_discount_limit()
	if limit is None:
		return

	if promotions_ignore_discount_limit():
		over = [row for row in manual_line_discounts(doc) if row["percent"] > limit + TOLERANCE]
		if over:
			lines = "<br>".join(
				_("Line {0} ({1}) is discounted {2}%.").format(
					row["idx"] or "", frappe.utils.escape_html(row["item_code"] or ""), _fmt(row["percent"])
				)
				for row in over
			)
			frappe.throw(
				discount_limit_message(limit, "manual") + "<br>" + lines,
				title=_("Discount too high"),
			)
		return

	source = "promotion" if (doc.get("coupon_code") or doc.get("retail_pricing_rule")) else "manual"

	items = doc.get("items") or []
	has_distributed = any(flt(item.get("distributed_discount_amount")) for item in items)
	fallback_share = 0.0 if has_distributed else invoice_discount_share(doc)

	over = []
	for item in items:
		percent = line_discount_percent(item, doc, fallback_share)
		if percent is not None and percent > limit + TOLERANCE:
			over.append((item, percent))

	if not over:
		if force or (getattr(doc, "flags", None) and doc.flags.get("retail_line_pricing")) or has_manual_line_discount(doc):
			_validate_total(doc, limit, source)
		return

	lines = "<br>".join(
		_("Line {0} ({1}) is discounted {2}%.").format(
			item.get("idx") or "", frappe.utils.escape_html(item.get("item_code") or ""), _fmt(percent)
		)
		for item, percent in over
	)
	frappe.throw(
		discount_limit_message(limit, source) + "<br>" + lines,
		title=_("Discount too high"),
	)


def _fmt(value):
	value = flt(value, 2)
	return str(int(value)) if value == int(value) else f"{value:g}"
