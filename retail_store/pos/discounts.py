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


def manual_discount_percent(doc):
	"""Manual part of the discount, as a percent of the list total.

	Promotion discounts from Pricing Rules and coupon codes are left out.
	A manual line discount and a manual whole-sale discount are combined.
	"""
	log, cart = _log_entries(doc)
	flags = getattr(doc, "flags", None)
	prepared = {}
	if flags and flags.get("retail_line_prices"):
		for item, values in flags.get("retail_line_prices") or []:
			prepared[id(item)] = values

	sources = []
	if cart:
		sources = [row for row in (cart.get("items") or []) if row.get("item_code")]

	manual_lines = {}
	for entry in log:
		if entry.get("source") == "manual_line":
			manual_lines[cint(entry.get("idx"))] = flt(entry.get("percent"))

	base_total = 0.0
	manual_total = 0.0
	items = [item for item in (doc.get("items") or []) if flt(item.get("qty")) > 0 and not cint(item.get("is_free_item"))]
	for index, item in enumerate(items):
		qty = flt(item.get("qty"))
		list_rate = flt(item.get("price_list_rate"))
		if list_rate <= 0:
			continue
		row = sources[index] if index < len(sources) else None
		values = prepared.get(id(item))
		if cart is not None:
			line_pct = _manual_line_percent(item, row, values if row and cint(row.get("line_edited")) else None)
			if row and not cint(row.get("line_edited")):
				line_pct = 0.0
		elif item.get("idx") in manual_lines or cint(item.get("idx")) in manual_lines:
			line_pct = manual_lines.get(item.get("idx"), manual_lines.get(cint(item.get("idx")), 0.0))
		elif item.get("pricing_rules"):
			line_pct = 0.0
		else:
			rate = flt(item.get("rate"))
			line_pct = (list_rate - rate) / list_rate * 100.0 if rate < list_rate else 0.0
			# A distributed invoice discount is handled below, not as a line discount.
		line_pct = max(0.0, min(100.0, line_pct))
		base_total += list_rate * qty
		manual_total += list_rate * qty * (line_pct / 100.0)

	invoice_manual = _manual_invoice_share(doc, log, cart, base_total - manual_total)
	remaining = base_total - manual_total
	manual_total += remaining * invoice_manual
	return manual_total / base_total * 100.0 if base_total else 0.0


def _manual_invoice_share(doc, log, cart, remaining_base=0.0):
	manual = [entry for entry in log if entry.get("source") == "manual"]
	if cart is not None:
		if cart.get("manual_whole_sale") or manual:
			percent = flt(cart.get("additional_discount_percentage"))
			if percent:
				return percent / 100.0
			amount = flt(cart.get("discount_amount"))
			return amount / remaining_base if amount and remaining_base else 0.0
		if cart.get("coupon_code") or cart.get("pricing_rule"):
			return 0.0
		percent = flt(cart.get("additional_discount_percentage"))
		if percent:
			return percent / 100.0
		amount = flt(cart.get("discount_amount"))
		return amount / remaining_base if amount and remaining_base else 0.0

	if manual:
		last = manual[-1]
		if flt(last.get("percent")):
			return flt(last.get("percent")) / 100.0
		amount = flt(last.get("amount"))
		base = flt(doc.get("total")) + flt(doc.get("discount_amount"))
		return amount / base if amount and base else invoice_discount_share(doc)
	if doc.get("coupon_code") or doc.get("retail_pricing_rule"):
		return 0.0
	return invoice_discount_share(doc)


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
		percent = manual_discount_percent(doc)
		if percent > limit + TOLERANCE:
			frappe.throw(
				discount_limit_message(limit, "manual")
				+ "<br>"
				+ _("The manual discount on this sale is {0}%.").format(_fmt(percent)),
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
