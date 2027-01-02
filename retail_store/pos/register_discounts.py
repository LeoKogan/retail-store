"""Selectable till discounts from standard ERPNext Pricing Rules and Coupon Codes.

The Add discount dialog lists active selling Pricing Rules that are valid today
and apply to this POS Profile's company, warehouse, and the sale's customer.
A rule that carries a Coupon Code is applied by setting that coupon on the
invoice, so ERPNext's own coupon / pricing-rule path runs. A rule with no
coupon is applied as the invoice or line discount ERPNext would compute from
the rule.

Customer applicability is enforced again on submit. Who applied each discount
is stored on Sales Invoice.retail_discount_log.
"""

from __future__ import annotations

import json

import frappe
from frappe import _
from frappe.utils import cint, flt, getdate, now_datetime, nowdate

from retail_store.pos.access import check_profile, parse_json, require_till
from retail_store.pos.discounts import (
	discount_is_subject_to_role_limit,
	discount_limit_message,
	get_discount_limit,
)


def _today():
	return getdate(nowdate())


def _rule_valid_today(rule) -> bool:
	today = _today()
	if cint(rule.get("disable")):
		return False
	if rule.get("valid_from") and getdate(rule.valid_from) > today:
		return False
	if rule.get("valid_upto") and getdate(rule.valid_upto) < today:
		return False
	return True


def customer_matches_rule(rule, customer: str | None) -> bool:
	"""True when the sale's customer is allowed to use this Pricing Rule."""
	applicable = (rule.get("applicable_for") or "").strip()
	if not applicable:
		return True
	if not customer:
		return False
	if applicable == "Customer":
		return rule.get("customer") == customer
	info = frappe.db.get_value(
		"Customer", customer, ["customer_group", "territory"], as_dict=True
	) or {}
	if applicable == "Customer Group":
		wanted = rule.get("customer_group")
		if not wanted:
			return False
		group = info.get("customer_group")
		if group == wanted:
			return True
		# Nested groups: a child of Employees still counts as Employees.
		try:
			from frappe.utils.nestedset import get_ancestors_of

			return wanted in (get_ancestors_of("Customer Group", group) or [])
		except Exception:
			return False
	if applicable == "Territory":
		return info.get("territory") == rule.get("territory")
	if applicable == "Sales Partner":
		return False
	if applicable == "Campaign":
		return False
	return True


def _coupon_for_rule(rule_name: str) -> dict | None:
	if not frappe.db.exists("DocType", "Coupon Code"):
		return None
	row = frappe.db.get_value(
		"Coupon Code",
		{"pricing_rule": rule_name},
		["name", "coupon_code", "coupon_name", "valid_from", "valid_upto", "maximum_use", "used"],
		as_dict=True,
	)
	return row


def coupon_document(value: str | None) -> str | None:
	"""The name of a Coupon Code, from the code the cashier sees or from the name itself.

	ERPNext names a coupon after its title, so the two differ ("CFM10" and "CFM Vendor's
	Discount"). An invoice links to the name: with the code it finds no promotion to apply
	and the sale can't be saved.
	"""
	if not value:
		return None
	return frappe.db.get_value("Coupon Code", {"coupon_code": value}, "name") or frappe.db.get_value(
		"Coupon Code", value, "name"
	)


def coupon_rule(value: str | None) -> str | None:
	name = coupon_document(value)
	return frappe.db.get_value("Coupon Code", name, "pricing_rule") if name else None


def keep_manual_beside_coupon(data: dict) -> None:
	"""Move a typed whole-sale discount to the lines when the coupon discounts the whole sale.

	ERPNext puts such a coupon in the invoice's own discount, which would replace the typed one.
	"""
	if not data.get("coupon_code") or not data.get("manual_whole_sale"):
		return
	percent, amount = flt(data.get("additional_discount_percentage")), flt(data.get("discount_amount"))
	if not percent and not amount:
		return
	rule = coupon_rule(data["coupon_code"])
	if not rule or frappe.db.get_value("Pricing Rule", rule, "apply_on") != "Transaction":
		return
	data["manual_sale_discount_percentage"] = percent
	data["manual_sale_discount_amount"] = 0 if percent else amount
	data["additional_discount_percentage"] = data["discount_amount"] = 0


def _coupon_valid(coupon) -> bool:
	if not coupon:
		return False
	today = _today()
	if coupon.get("valid_from") and getdate(coupon.valid_from) > today:
		return False
	if coupon.get("valid_upto") and getdate(coupon.valid_upto) < today:
		return False
	if cint(coupon.get("maximum_use")) and cint(coupon.get("used")) >= cint(coupon.maximum_use):
		return False
	return True


def _rule_matches_profile(rule, profile) -> bool:
	if rule.get("company") and rule.company != profile.company:
		return False
	if rule.get("warehouse") and rule.warehouse != profile.warehouse:
		return False
	if rule.get("selling") is not None and not cint(rule.selling):
		return False
	return True


def serialize_rule(rule, coupon=None) -> dict:
	coupon = coupon if coupon is not None else _coupon_for_rule(rule.name)
	return {
		"name": rule.name,
		"title": rule.title or rule.name,
		"apply_on": rule.apply_on,
		"discount_percentage": flt(rule.discount_percentage),
		"discount_amount": flt(rule.discount_amount),
		"rate_or_discount": rule.rate_or_discount,
		"applicable_for": rule.applicable_for,
		"customer_group": rule.customer_group,
		"coupon_code": (coupon.coupon_code or coupon.name) if coupon else None,
		"coupon_name": coupon.coupon_name if coupon else None,
	}


@frappe.whitelist()
def list_selectable_discounts(pos_profile: str, customer: str | None = None) -> list[dict]:
	"""Active Pricing Rules the current customer may use on this till."""
	require_till()
	check_profile(pos_profile)
	profile = frappe.get_cached_doc("POS Profile", pos_profile)
	fields = [
		"name", "title", "apply_on", "price_or_product_discount", "rate_or_discount",
		"discount_percentage", "discount_amount", "selling", "disable", "valid_from",
		"valid_upto", "company", "warehouse", "applicable_for", "customer",
		"customer_group", "territory", "coupon_code_based",
	]
	meta = frappe.get_meta("Pricing Rule")
	fields = [f for f in fields if meta.has_field(f) or f == "name"]
	rules = frappe.get_all("Pricing Rule", filters={"disable": 0, "selling": 1}, fields=fields)
	out = []
	for rule in rules:
		if rule.get("price_or_product_discount") and rule.price_or_product_discount != "Price":
			continue
		if not _rule_valid_today(rule) or not _rule_matches_profile(rule, profile):
			continue
		if not customer_matches_rule(rule, customer):
			continue
		coupon = _coupon_for_rule(rule.name)
		if cint(rule.get("coupon_code_based")) and not _coupon_valid(coupon):
			continue
		if coupon and not _coupon_valid(coupon):
			continue
		out.append(serialize_rule(rule, coupon))
	out.sort(key=lambda r: (r["title"] or "").lower())
	return out


def apply_rule_to_cart(data: dict, rule_name: str) -> dict:
	"""Put the chosen rule (or its coupon) onto the cart payload."""
	profile = frappe.get_cached_doc("POS Profile", data["pos_profile"])
	rule = frappe.get_doc("Pricing Rule", rule_name)
	if not _rule_valid_today(rule) or not _rule_matches_profile(rule, profile):
		frappe.throw(_("Discount {0} is not available on this register today.").format(rule.title or rule.name))
	customer = data.get("customer") or profile.customer
	if not customer_matches_rule(rule, customer):
		frappe.throw(
			_("Discount {0} is not available for this customer.").format(rule.title or rule.name),
			title=_("Customer does not match"),
		)
	coupon = _coupon_for_rule(rule.name)
	if coupon and not _coupon_valid(coupon):
		frappe.throw(_("The coupon for {0} is not valid today.").format(rule.title or rule.name))

	percent = flt(rule.discount_percentage)
	amount = flt(rule.discount_amount)
	if discount_is_subject_to_role_limit("promotion"):
		limit = get_discount_limit()
		if limit is not None and percent and percent > limit + 0.01:
			frappe.throw(discount_limit_message(limit, "promotion"), title=_("Manager needed"))

	# A chosen promotion replaces the one before it. The typed discount stays.
	if data.get("pricing_rule") and not data.get("coupon_code"):
		data["additional_discount_percentage"], data["discount_amount"] = (
			flt(data.get("manual_sale_discount_percentage")), flt(data.get("manual_sale_discount_amount"))
		)
		data["manual_sale_discount_percentage"] = data["manual_sale_discount_amount"] = 0
	data["coupon_code"] = ""
	data["pricing_rule"] = rule.name
	data["pricing_rule_title"] = rule.title or rule.name
	data["discount_applied_by"] = frappe.session.user
	if coupon:
		data["coupon_code"] = coupon.coupon_code or coupon.name
		# A coupon can sit beside a manual whole-sale discount in additional_discount.
	elif rule.apply_on == "Transaction" or not rule.apply_on:
		# Keep a manual whole-sale discount beside this promotion.
		if data.get("manual_whole_sale") and not data.get("manual_sale_discount_percentage") and not data.get("manual_sale_discount_amount"):
			data["manual_sale_discount_percentage"] = data.get("additional_discount_percentage") or 0
			data["manual_sale_discount_amount"] = data.get("discount_amount") or 0
		if percent:
			data["additional_discount_percentage"] = percent
			data["discount_amount"] = 0
		elif amount:
			data["discount_amount"] = amount
			data["additional_discount_percentage"] = 0
	else:
		# Item / group / brand: put the rule's percent on matching lines.
		for row in data.get("items") or []:
			if _line_matches_rule(rule, row.get("item_code")):
				if percent:
					row["discount_percentage"] = percent
					if row.get("line_discount_type") == "$":
						row["line_discount_type"] = "%"
						row["discount_amount"] = 0
					row["line_discount_applied_by"] = frappe.session.user
	data["discount_log"] = _append_log(
		data.get("discount_log"),
		source="coupon" if coupon else "pricing_rule",
		pricing_rule=rule.name,
		title=rule.title or rule.name,
		coupon_code=data.get("coupon_code"),
		percent=percent or None,
		amount=amount or None,
	)
	return data


def _line_matches_rule(rule, item_code: str | None) -> bool:
	if not item_code:
		return False
	if rule.apply_on == "Item Code":
		return bool(frappe.db.exists("Pricing Rule Item Code", {"parent": rule.name, "item_code": item_code}))
	item = frappe.db.get_value("Item", item_code, ["item_group", "brand"], as_dict=True) or {}
	if rule.apply_on == "Item Group":
		return bool(frappe.db.exists("Pricing Rule Item Group", {"parent": rule.name, "item_group": item.get("item_group")}))
	if rule.apply_on == "Brand":
		return bool(frappe.db.exists("Pricing Rule Brand", {"parent": rule.name, "brand": item.get("brand")}))
	return True


def _append_log(existing, **entry) -> list:
	rows = existing if isinstance(existing, list) else parse_json(existing, []) or []
	entry["user"] = frappe.session.user
	entry["applied_at"] = str(now_datetime())
	rows.append(entry)
	return rows


def ensure_manual_discount_logged(data: dict) -> dict:
	"""Record a hand-typed % / $ discount once, with the cashier who applied it."""
	if (data.get("pricing_rule") or data.get("coupon_code")) and not data.get("manual_whole_sale"):
		return data
	percent = flt(data.get("additional_discount_percentage"))
	amount = flt(data.get("discount_amount"))
	if not percent and not amount:
		return data
	log = data.get("discount_log") or []
	if isinstance(log, str):
		log = parse_json(log, []) or []
	last = log[-1] if log else None
	if (
		last
		and last.get("source") == "manual"
		and flt(last.get("percent")) == percent
		and flt(last.get("amount")) == amount
	):
		data["discount_log"] = log
		return data
	return record_manual_discount(data)


def record_manual_discount(data: dict) -> dict:
	percent = flt(data.get("additional_discount_percentage"))
	amount = flt(data.get("discount_amount"))
	if not percent and not amount:
		return data
	data["discount_log"] = _append_log(
		data.get("discount_log"),
		source="manual",
		percent=percent or None,
		amount=amount or None,
		title=f"{percent:g}%" if percent else f"${amount:.2f}",
	)
	data["discount_applied_by"] = frappe.session.user
	return data


def write_discount_log(doc, data: dict) -> None:
	if not doc.meta.has_field("retail_discount_log"):
		return
	log = data.get("discount_log") or []
	if isinstance(log, str):
		log = parse_json(log, [])
	doc.retail_discount_log = json.dumps(log) if log else None
	if doc.meta.has_field("retail_discount_applied_by"):
		doc.retail_discount_applied_by = data.get("discount_applied_by") or (
			log[-1]["user"] if log else None
		)
	if doc.meta.has_field("retail_pricing_rule"):
		doc.retail_pricing_rule = data.get("pricing_rule")


def validate_selected_discount(doc, method=None) -> None:
	"""Refuse a submitted sale whose Pricing Rule does not match the customer."""
	if doc.doctype not in ("POS Invoice", "Sales Invoice"):
		return
	rule_name = doc.get("retail_pricing_rule")
	if not rule_name and doc.get("coupon_code"):
		rule_name = coupon_rule(doc.coupon_code)
	if not rule_name:
		return
	if not frappe.db.exists("Pricing Rule", rule_name):
		return
	rule = frappe.get_doc("Pricing Rule", rule_name)
	if not customer_matches_rule(rule, doc.customer):
		frappe.throw(
			_("Discount {0} is not available for customer {1}.").format(
				rule.title or rule.name, doc.customer_name or doc.customer
			),
			title=_("Customer does not match"),
		)
	if not _rule_valid_today(rule):
		frappe.throw(_("Discount {0} is not valid today.").format(rule.title or rule.name))


def parse_log(raw) -> list:
	if not raw:
		return []
	if isinstance(raw, list):
		return raw
	try:
		return json.loads(raw)
	except Exception:
		return []


def closing_discount_summary(pos_opening_entry: str) -> str:
	"""Per-cashier discount lines saved with a POS Closing Entry."""
	from retail_store.pos.close_preview import discounts_by_cashier

	opening = frappe.get_doc("POS Opening Entry", pos_opening_entry)
	# Only sales of the web register: the closing of the desk till stays as it was.
	names = frappe.get_all(
		"Sales Invoice",
		filters={"docstatus": 1, "is_return": 0, "retail_web_register": 1, "retail_opening_entry": opening.name},
		pluck="name",
	)
	return "\n".join(
		f"{row['cashier']}: {row['discounted_sales']} sale(s), discount {row['discount_total']:.2f}"
		for row in discounts_by_cashier(opening, names)
		if row["discounted_sales"]
	)


def add_closing_discount_summary(doc, method=None) -> None:
	if not doc.get("pos_opening_entry"):
		return
	summary = closing_discount_summary(doc.pos_opening_entry)
	if doc.meta.has_field("retail_discount_summary"):
		doc.retail_discount_summary = summary
	if method == "on_submit" and summary:
		html = "<br>".join(frappe.utils.escape_html(line) for line in summary.splitlines())
		doc.add_comment("Comment", _("Discounts by cashier this shift:<br>{0}").format(html))


def _took_effect(data: dict, rule_name: str, priced: dict) -> bool:
	"""False when the chosen discount took nothing off, for example below its minimum quantity."""
	rule = frappe.get_cached_doc("Pricing Rule", rule_name)
	if rule.apply_on == "Transaction":
		if flt(rule.discount_percentage):
			return flt(priced.get("additional_discount_percentage")) == flt(rule.discount_percentage)
		return flt(priced.get("discount_amount")) == flt(rule.discount_amount)
	if data.get("coupon_code"):
		return any(
			flt(row.get("rate")) < flt(row.get("price_list_rate")) or row.get("is_free_item")
			for row in priced.get("items") or []
		)
	return any(_line_matches_rule(rule, row.get("item_code")) for row in data.get("items") or [])


@frappe.whitelist(methods=["POST"])
def apply_selectable_discount(cart=None, pricing_rule: str | None = None) -> dict:
	require_till()
	from retail_store.pos.register import price_cart

	data = parse_json(cart, {})
	if not pricing_rule:
		frappe.throw(_("Choose a discount."))
	data = apply_rule_to_cart(data, pricing_rule)
	priced = price_cart(data)
	if not _took_effect(data, pricing_rule, priced):
		frappe.throw(_("This discount doesn't apply to the items in this sale."))
	priced["cart"] = data
	return priced
