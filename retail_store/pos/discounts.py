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
	"""Whether this discount is checked against the cashier's role limit.

	``source`` is ``manual`` (% / $ typed on the till) or ``promotion``
	(a Pricing Rule or Coupon Code).

	Owner decision: promotions are not exempt. Every discount counts toward
	the role limit (managers 50%, others 25%).
	"""
	return True


def manager_can_give_larger_discount(user=None):
	"""Whether a store manager can approve a larger discount than this user can."""
	user = user or frappe.session.user
	limit = get_discount_limit(user)
	if limit is None:
		return False
	if set(frappe.get_roles(user)).intersection(MANAGER_ROLES):
		return False
	return flt(limit) < flt(_setting("max_discount_manager", DEFAULT_MANAGER_LIMIT))


def discount_limit_message(limit, source="manual"):
	"""Clear refusal text. A promotion over the cashier's limit needs a manager."""
	text = _("Max discount for your role is {0}%.").format(_fmt(limit))
	if source == "promotion":
		if manager_can_give_larger_discount():
			text += " " + _("This promotion is over your limit. A manager is needed to apply it.")
		else:
			text += " " + _("This promotion is over your limit.")
	return text


def get_discount_limit(user=None):
	"""The highest limit among the user's roles, in percent. None means no limit."""
	user = user or frappe.session.user
	if user == "Administrator":
		return None

	roles = set(frappe.get_roles(user))
	if roles.intersection(EXEMPT_ROLES):
		return None

	if roles.intersection(MANAGER_ROLES):
		return _setting("max_discount_manager", DEFAULT_MANAGER_LIMIT)
	# Everyone else, with or without a store role, gets the employee limit.
	return _setting("max_discount_employee", DEFAULT_EMPLOYEE_LIMIT)


def _setting(fieldname, default):
	"""A limit from Retail Store Settings. Only an empty value falls back to the default; 0 is kept."""
	if not frappe.get_meta("Retail Store Settings").has_field(fieldname):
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


def validate_invoice(doc, method=None, force=False):
	"""doc_events validate on POS Invoice and Sales Invoice."""
	if not force and not is_pos_document(doc):
		return
	if cint(doc.get("is_return")):
		return
	# The marker only exists on Sales Invoice, and only where the backfill fields are installed.
	if doc.get("is_backfilled_sale"):
		return

	source = "promotion" if (doc.get("coupon_code") or doc.get("retail_pricing_rule")) else "manual"
	if not discount_is_subject_to_role_limit(source):
		return

	limit = get_discount_limit()
	if limit is None:
		return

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
