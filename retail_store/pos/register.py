"""Web register APIs: search, cart, park / retrieve, pay, history, display.

Every sale follows POS Settings: a Sales Invoice in Sales Invoice mode, or a
POS Invoice in POS Invoice mode. A parked sale is a draft of that same type.
Open / close reuse retail_store.pos.cash. Cash in / out reuse till_cash.
Taxes come from the POS Profile's Sales Taxes and Charges Template.
"""

from __future__ import annotations

import frappe
from frappe import _
from frappe.utils import cint, flt, now_datetime, today

from retail_store.pos.access import allow_add_product, check_profile, parse_json, require_till
from retail_store.pos.invoice_mode import get_sale_doctype, item_doctype, mark_pos_sale
from retail_store.pos.cash import _profile_modes, list_pos_profiles
from retail_store.pos.cash_rounding import apply_cash_rounding, rounding_preview
from retail_store.pos.discounts import (
	get_discount_limit,
	manager_can_give_larger_discount,
	validate_invoice as validate_discount,
)
from retail_store.pos.gift_cards import get_expired_mode, get_mode_of_payment as gift_card_mode
from retail_store.pos.helcim import charge_card, is_card_mode
from retail_store.pos.payments import cap_non_cash, change_due, money, paid_total, remaining
from retail_store.store_credit import get_mode_of_payment as store_credit_mode
from retail_store.store_credit import get_till_credit, is_walk_in_customer

DISPLAY_KEY = "retail_web_pos_display"



def sale_opening_error(shift, pos_profile: str | None) -> str | None:
	"""Why a checkout must be refused, or None when this cashier has the profile open."""
	if not shift:
		return "Open the register before taking a payment."
	shift_profile = shift.get("pos_profile") if isinstance(shift, dict) else getattr(shift, "pos_profile", None)
	if pos_profile and shift_profile and shift_profile != pos_profile:
		return (
			f"Open the register for {pos_profile} before taking a payment. "
			f"Your open register is {shift_profile}."
		)
	return None


def _draft_is_backfilled(data: dict) -> bool:
	"""History imports post past sales without a shift. Same exemption as the discount limit."""
	name = (data or {}).get('name')
	if not name:
		return False
	for dt in (get_sale_doctype(), 'Sales Invoice', 'POS Invoice'):
		if not frappe.db.exists(dt, name):
			continue
		if frappe.get_meta(dt).has_field('is_backfilled_sale'):
			return bool(frappe.db.get_value(dt, name, 'is_backfilled_sale'))
		return False
	return False


def require_open_register(pos_profile: str | None, data: dict | None = None):
	"""Reject a sale unless this cashier has an open POS Opening Entry for that profile."""
	if data and _draft_is_backfilled(data):
		return _open_shift()
	shift = _open_shift()
	message = sale_opening_error(shift, pos_profile)
	if message:
		frappe.throw(_(message))
	return shift


def return_block_reason(*, is_return=0, grand_total=0, fully_returned=False) -> str | None:
	"""Why a return must be refused, or None when the invoice can be returned."""
	if cint(is_return):
		return "This invoice is itself a return and cannot be returned."
	if flt(grand_total) < 0:
		return "A sale with a negative total cannot be returned."
	if fully_returned:
		return "This sale has already been fully returned."
	return None


def _is_fully_returned(doc) -> bool:
	"""True when submitted returns already cover every sold quantity."""
	returns = frappe.get_all(
		doc.doctype,
		filters={"return_against": doc.name, "docstatus": 1, "is_return": 1},
		pluck="name",
	)
	if not returns:
		return False
	sold: dict[str, float] = {}
	for row in doc.items:
		sold[row.item_code] = sold.get(row.item_code, 0) + abs(flt(row.qty))
	returned: dict[str, float] = {}
	child = doc.doctype + " Item"
	for row in frappe.get_all(child, filters={"parent": ["in", returns]}, fields=["item_code", "qty"]):
		returned[row.item_code] = returned.get(row.item_code, 0) + abs(flt(row.qty))
	return bool(sold) and all(returned.get(code, 0) + 1e-9 >= qty for code, qty in sold.items())


def _preferred_profile(profiles: list[str], shift) -> str | None:
	"""Open shift first, then the profile marked default for this user, then the first allowed profile."""
	if shift and shift.get("pos_profile"):
		return shift.pos_profile
	if not profiles:
		return None
	default = frappe.db.get_value(
		"POS Profile User",
		{"user": frappe.session.user, "default": 1, "parent": ["in", profiles]},
		"parent",
	)
	if default:
		return default
	return profiles[0]


def _open_shift(user: str | None = None, pos_profile: str | None = None):
	"""Open POS Opening Entry for this cashier, or for their profile if another user opened it."""
	user = user or frappe.session.user
	fields = ["name", "pos_profile", "company", "period_start_date", "user"]
	own = frappe.db.get_value(
		"POS Opening Entry",
		{"user": user, "status": "Open", "docstatus": 1},
		fields,
		as_dict=True,
	)
	if own and (not pos_profile or own.pos_profile == pos_profile):
		return own
	profile = pos_profile
	if not profile:
		profiles = list_pos_profiles()
		profile = _preferred_profile(profiles, own)
	if not profile:
		return own
	shared = frappe.db.get_value(
		"POS Opening Entry",
		{"pos_profile": profile, "status": "Open", "docstatus": 1},
		fields,
		as_dict=True,
		order_by="period_start_date desc",
	)
	return shared or own


def _profile_doc(pos_profile: str):
	check_profile(pos_profile)
	return frappe.get_cached_doc("POS Profile", pos_profile)


def _default_customer(profile) -> str | None:
	return profile.customer or frappe.db.get_single_value("Selling Settings", "customer")


def _item_price(item_code: str, price_list: str | None) -> float:
	if price_list:
		rate = frappe.db.get_value(
			"Item Price",
			{"item_code": item_code, "price_list": price_list, "selling": 1},
			"price_list_rate",
		)
		if rate is not None:
			return flt(rate)
	return flt(frappe.db.get_value("Item", item_code, "standard_rate"))


def _available_qty(item_code: str, warehouse: str | None) -> float:
	if not warehouse:
		return 0.0
	return flt(frappe.db.get_value("Bin", {"item_code": item_code, "warehouse": warehouse}, "actual_qty"))


def _serialize_item(item_code: str, profile) -> dict:
	item = frappe.db.get_value(
		"Item",
		item_code,
		["name", "item_code", "item_name", "stock_uom", "image", "disabled", "is_sales_item", "has_batch_no", "has_serial_no"],
		as_dict=True,
	)
	if not item:
		frappe.throw(_("Item {0} was not found.").format(item_code))
	return {
		"item_code": item.item_code,
		"item_name": item.item_name,
		"stock_uom": item.stock_uom,
		"image": item.image,
		"rate": _item_price(item.item_code, profile.selling_price_list),
		"open_price": _item_price(item.item_code, profile.selling_price_list) <= 0,
		"available_qty": _available_qty(item.item_code, profile.warehouse),
		"disabled": item.disabled,
	}


def _quick_tiles() -> list[dict]:
	if not frappe.db.exists("DocType", "POS Quick Add Tile"):
		return []
	rows = frappe.get_all(
		"POS Quick Add Tile",
		filters={"parent": "Retail Store Settings", "enabled": 1},
		fields=["label", "item", "idx"],
		order_by="idx asc",
	)
	return rows


def _publish_display(pos_profile: str, payload: dict) -> None:
	frappe.cache().set_value(f"{DISPLAY_KEY}:{pos_profile}", payload)


def _amount_due(doc) -> float:
	"""Cash sales settle at the nickel-rounded total. Other sales stay at the cent."""
	if flt(doc.get("rounding_adjustment")) and doc.get("rounded_total") is not None:
		return flt(doc.rounded_total)
	return flt(doc.grand_total)


def _display_pricing(doc):
	"""Pre-tax whole-sale discount and taxes from the same ERPNext calculation.

	ERPNext stores a Grand Total discount including tax, and keeps tax_amount
	at its value before that discount. The stored invoice is left unchanged.
	"""
	discount = doc.discount_amount
	taxes = [
		{"description": t.description, "rate": t.rate, "tax_amount": t.tax_amount}
		for t in (doc.taxes or [])
	]
	if (
		flt(discount)
		and doc.get("apply_discount_on") == "Grand Total"
		and not cint(doc.get("is_cash_or_non_trade_discount"))
		and doc.taxes
	):
		distributed = [row.get("distributed_discount_amount") for row in doc.items]
		adjusted = [t.get("tax_amount_after_discount_amount") for t in doc.taxes]
		inclusive = any(cint(t.get("included_in_print_rate")) for t in doc.taxes)
		if all(value is not None for value in adjusted):
			if not inclusive:
				discount = flt(
					sum(flt(row.amount) for row in doc.items) - flt(doc.net_total), 2
				)
			elif any(value is not None for value in distributed):
				discount = flt(sum(flt(value) for value in distributed), 2)
			else:
				return discount, taxes
			for tax, value in zip(taxes, adjusted):
				tax["tax_amount"] = value
	return discount, taxes


def _invoice_payload(doc) -> dict:
	items = []
	for row in doc.items:
		items.append(
			{
				"item_code": row.item_code,
				"item_name": row.item_name,
				"qty": row.qty,
				"rate": row.rate,
				"price_list_rate": row.price_list_rate,
				"discount_percentage": row.discount_percentage,
				"discount_amount": row.get("discount_amount"),
				"is_free_item": row.get("is_free_item") or 0,
				"amount": row.amount,
			}
		)
	display_discount, taxes = _display_pricing(doc)
	payments = [
		{
			"mode_of_payment": p.mode_of_payment,
			"amount": p.amount,
			"gift_card": p.get("gift_card"),
			"reference_no": p.get("reference_no"),
			"helcim_transaction": p.get("helcim_transaction"),
		}
		for p in (doc.payments or [])
		if flt(p.amount)
	]
	return {
		"name": doc.name,
		"posting_date": str(doc.get("posting_date")) if doc.get("posting_date") else None,
		"posting_time": str(doc.get("posting_time")) if doc.get("posting_time") is not None else None,
		"customer": doc.customer,
		"customer_name": doc.customer_name,
		"pos_profile": doc.pos_profile,
		"items": items,
		"taxes": taxes,
		"payments": payments,
		"net_total": doc.net_total,
		"total_taxes_and_charges": doc.total_taxes_and_charges,
		"grand_total": doc.grand_total,
		"discount_amount": doc.discount_amount,
		"display_discount_amount": display_discount,
		"additional_discount_percentage": doc.additional_discount_percentage,
		"coupon_code": doc.get("coupon_code"),
		"pricing_rule": doc.get("retail_pricing_rule"),
		"discount_log": doc.get("retail_discount_log"),
		"remarks": doc.remarks,
		"taxes_and_charges": doc.taxes_and_charges,
		"item_count": sum(flt(i["qty"]) for i in items),
		"remaining": remaining(_amount_due(doc), payments),
		"change": change_due(_amount_due(doc), payments),
		"docstatus": doc.docstatus,
		"cash_rounding": rounding_preview(doc.grand_total, doc.currency),
		"rounded_total": doc.get("rounded_total"),
		"rounding_adjustment": doc.get("rounding_adjustment"),
		"doctype": doc.doctype,
	}



def _assert_register_payments(payments, profile=None) -> None:
	"""Refuse a mode that is hidden on the till, including Clover, ECOM, Credit Card and Other."""
	for pay in payments or []:
		mode = pay.get("mode_of_payment") if isinstance(pay, dict) else pay.mode_of_payment
		amount = pay.get("amount") if isinstance(pay, dict) else pay.amount
		if not mode or not flt(amount):
			continue
		if mode == "Exchange Clearing":
			continue
		if profile is not None and _mode_hidden(profile, mode):
			frappe.throw(_("{0} is hidden on this till and cannot be used for a new payment.").format(mode))


def _build_invoice(data: dict, draft_name: str | None = None):
	profile = _profile_doc(data["pos_profile"])
	doctype = get_sale_doctype()
	if draft_name:
		doc = _load_sale(draft_name)
		if cint(doc.docstatus) != 0:
			frappe.throw(_("Sale {0} is no longer a draft.").format(draft_name))
		doc.items = []
		doc.taxes = []
		doc.payments = []
	else:
		doc = frappe.new_doc(doctype)

	customer = data.get("customer") or _default_customer(profile)
	if not customer:
		frappe.throw(_("Set a walk-in Customer on the POS Profile, or add a customer to the sale."))

	doc.customer = customer
	doc.customer_group = frappe.db.get_value("Customer", customer, "customer_group") or doc.customer_group
	doc.company = profile.company
	doc.pos_profile = profile.name
	mark_pos_sale(doc, _opening_name(profile.name))
	doc.set_warehouse = profile.warehouse
	doc.selling_price_list = profile.selling_price_list
	doc.currency = profile.currency or frappe.get_cached_value("Company", profile.company, "default_currency")
	doc.posting_date = today()
	doc.remarks = (data.get("remarks") or "").strip() or None
	if data.get("coupon_code") and doc.meta.has_field("coupon_code"):
		doc.coupon_code = data.get("coupon_code")
	from retail_store.pos.register_discounts import ensure_manual_discount_logged, write_discount_log

	ensure_manual_discount_logged(data)
	write_discount_log(doc, data)
	if data.get("additional_discount_percentage"):
		doc.additional_discount_percentage = flt(data.get("additional_discount_percentage"))
		doc.apply_discount_on = data.get("apply_discount_on") or "Grand Total"
	elif data.get("discount_amount"):
		doc.discount_amount = flt(data.get("discount_amount"))
		doc.apply_discount_on = data.get("apply_discount_on") or "Grand Total"
	else:
		doc.additional_discount_percentage = 0
		doc.discount_amount = 0

	if cint(data.get("redeem_loyalty_points")):
		doc.redeem_loyalty_points = 1
		doc.loyalty_points = cint(data.get("loyalty_points"))

	for row in data.get("items") or []:
		item_code = row.get("item_code")
		if not item_code:
			continue
		doc.append(
			"items",
			{
				"item_code": item_code,
				"qty": flt(row.get("qty") or 1),
				"rate": flt(row.get("rate")) if row.get("rate") not in (None, "") else None,
				"discount_percentage": flt(row.get("discount_percentage")),
				"warehouse": profile.warehouse,
			},
		)
		note = (row.get("note") or "").strip()
		if note and doc.items[-1].meta.has_field("retail_line_note"):
			doc.items[-1].retail_line_note = note

	if not doc.items:
		frappe.throw(_("Add at least one item."))

	# Cart can override the profile template (Tax link on the footer), including
	# a blank value for tax-exempt. Missing key keeps the POS Profile default.
	if "taxes_and_charges" in data:
		doc.taxes_and_charges = data.get("taxes_and_charges") or None
	elif profile.taxes_and_charges:
		doc.taxes_and_charges = profile.taxes_and_charges

	from retail_store.pos.line_pricing import apply_lines, prepare_lines

	line_prices = prepare_lines(doc, data, profile)
	for item, values in line_prices:
		item.price_list_rate = values["price_list_rate"]
	doc.set_missing_values()
	apply_lines(line_prices)
	if doc.taxes_and_charges and not doc.taxes:
		from erpnext.controllers.accounts_controller import get_taxes_and_charges

		for tax in get_taxes_and_charges("Sales Taxes and Charges Template", doc.taxes_and_charges):
			doc.append("taxes", tax)
	if not doc.taxes_and_charges:
		doc.taxes = []
	doc.calculate_taxes_and_totals()
	if not doc.ignore_pricing_rule:
		from erpnext.accounts.doctype.pricing_rule.utils import apply_pricing_rule_on_transaction
		apply_pricing_rule_on_transaction(doc)
		apply_lines(line_prices)
		doc.calculate_taxes_and_totals()
	from retail_store.pos.register_discounts import validate_selected_discount

	flags = getattr(doc, "flags", None)
	if flags is not None:
		flags.retail_line_pricing = True
		flags.retail_cart = data
		flags.retail_line_prices = line_prices
	from retail_store.pos.line_pricing import write_line_discount_log

	write_line_discount_log(doc, data, line_prices)
	validate_selected_discount(doc)
	from retail_store.pos.manual_sale_discount import apply_manual_sale_discount

	apply_manual_sale_discount(doc, data)
	validate_discount(doc)

	_assert_register_payments(data.get("payments") or [], profile)
	for pay in data.get("payments") or []:
		if not pay.get("mode_of_payment") or not flt(pay.get("amount")):
			continue
		child = {"mode_of_payment": pay["mode_of_payment"], "amount": flt(pay["amount"], 2)}
		if pay.get("gift_card") and doc.meta.get_field("payments") and frappe.get_meta("Sales Invoice Payment").has_field("gift_card"):
			child["gift_card"] = pay.get("gift_card")
		for field in ("reference_no", "helcim_transaction"):
			if pay.get(field) and frappe.get_meta("Sales Invoice Payment").has_field(field):
				child[field] = pay.get(field)
		doc.append("payments", child)

	apply_cash_rounding(doc)
	return doc


@frappe.whitelist()
def get_boot() -> dict:
	require_till()
	from retail_store.pos.helcim import get_card_timeout_seconds
	shift = _open_shift()
	profiles = list_pos_profiles()
	pos_profile = _preferred_profile(profiles, shift)
	context = {
		"user": frappe.session.user,
		"full_name": frappe.utils.get_fullname(frappe.session.user),
		"profiles": profiles,
		"shift": shift,
		"allow_add_product": allow_add_product(),
		"quick_tiles": _quick_tiles(),
		"store_credit_mode": store_credit_mode(),
		"gift_card_mode": gift_card_mode(),
		"expired_gift_card_mode": get_expired_mode(),
		"can_manage_cash": False,
		"discount_limit": get_discount_limit(),
		"discount_manager_override": manager_can_give_larger_discount(),
		"date_format": frappe.db.get_single_value("System Settings", "date_format") or "yyyy-mm-dd",
		"time_zone": frappe.utils.get_system_timezone(),
		"helcim_timeout_seconds": get_card_timeout_seconds(pos_profile=pos_profile),
	}
	from retail_store.pos.till_cash import can_manage_till_cash

	context["can_manage_cash"] = can_manage_till_cash()
	if pos_profile:
		profile = _profile_doc(pos_profile)
		company = profile.company
		context.update(
			{
				"pos_profile": pos_profile,
				"company": company,
				"company_name": frappe.db.get_value("Company", company, "company_name") or company,
				"currency": profile.currency
				or frappe.get_cached_value("Company", company, "default_currency"),
				"warehouse": profile.warehouse,
				"customer": _default_customer(profile),
				"modes": _payment_modes(profile),
				"taxes_and_charges": profile.taxes_and_charges,
				"tax_templates": list_tax_templates(company),
			}
		)
		if shift:
			context["opening"] = shift
	return context


def list_tax_templates(company: str | None = None) -> list[dict]:
	"""Sales Taxes and Charges Templates the cashier can pick, plus tax-exempt."""
	filters = {"disabled": 0} if frappe.get_meta("Sales Taxes and Charges Template").has_field("disabled") else {}
	if company:
		filters["company"] = company
	rows = frappe.get_all(
		"Sales Taxes and Charges Template",
		filters=filters,
		fields=["name", "title", "company", "is_default"],
		order_by="title asc, name asc",
	)
	return rows


def _payment_modes(profile) -> list[dict]:
	modes = _profile_modes(profile.name)
	gift = gift_card_mode()
	expired = get_expired_mode()
	credit = store_credit_mode()
	visible_n = 0
	for i, mode in enumerate(modes, start=1):
		mode["hidden"] = _mode_hidden(profile, mode["mode_of_payment"])
		if not mode["hidden"]:
			visible_n += 1
		mode["n"] = visible_n if not mode["hidden"] else i
		mode["is_card"] = is_card_mode(mode["mode_of_payment"], mode.get("type"))
		mode["is_gift_card"] = mode["mode_of_payment"] == gift
		mode["is_expired_gift_card"] = mode["mode_of_payment"] == expired
		mode["is_store_credit"] = mode["mode_of_payment"] == credit
		mode["needs_customer"] = mode["is_store_credit"]
	return modes


def _mode_hidden(profile, mode_of_payment: str) -> bool:
	"""Clover stays on the profile for historical sales but is hidden on the till."""
	hidden = (profile.get("retail_hidden_payment_modes") or "") if hasattr(profile, "get") else ""
	if not hidden and frappe.get_meta("POS Profile").has_field("retail_hidden_payment_modes"):
		hidden = frappe.db.get_value("POS Profile", profile.name, "retail_hidden_payment_modes") or ""
	names = {part.strip().lower() for part in hidden.split(",") if part.strip()}
	if mode_of_payment.lower() in names:
		return True
	lower = (mode_of_payment or "").strip().lower()
	# Clover stays hidden. ECOM, Credit Card and Other are not offered on the web till.
	if "clover" in lower or "ecom" in lower or lower in ("credit card", "other"):
		return True
	return False


@frappe.whitelist()
def search_items(query: str = "", pos_profile: str | None = None, limit: int = 20) -> list[dict]:
	"""Match barcode, item code, or name. A barcode scan is an exact hit."""
	require_till()
	query = (query or "").strip()
	if not query or not pos_profile:
		return []
	profile = _profile_doc(pos_profile)

	exact = frappe.db.get_value("Item Barcode", {"barcode": query}, "parent")
	if not exact and frappe.db.exists("Item", query):
		exact = query
	if exact:
		return [_serialize_item(exact, profile)]

	like = f"%{query}%"
	rows = frappe.get_all(
		"Item",
		filters={"disabled": 0, "is_sales_item": 1, "has_variants": 0},
		or_filters=[
			["item_code", "like", like],
			["item_name", "like", like],
			["description", "like", like],
		],
		fields=["item_code"],
		limit=cint(limit) or 20,
	)
	# Supplier part numbers (supplier code).
	if frappe.db.exists("DocType", "Item Supplier"):
		for parent in frappe.get_all(
			"Item Supplier", filters={"supplier_part_no": ["like", like]}, pluck="parent", limit=10
		):
			if parent not in {r.item_code for r in rows}:
				rows.append(frappe._dict(item_code=parent))
	return [_serialize_item(r.item_code, profile) for r in rows]


@frappe.whitelist()
def get_item(item_code: str, pos_profile: str) -> dict:
	require_till()
	return _serialize_item(item_code, _profile_doc(pos_profile))


@frappe.whitelist()
def search_customers(query: str, limit: int = 20) -> list[dict]:
	require_till()
	query = (query or "").strip()
	filters = {"disabled": 0}
	or_filters = None
	if query:
		like = f"%{query}%"
		or_filters = [
			["name", "like", like],
			["customer_name", "like", like],
			["mobile_no", "like", like],
			["email_id", "like", like],
		]
	return frappe.get_all(
		"Customer",
		filters=filters,
		or_filters=or_filters,
		fields=["name", "customer_name", "customer_group", "mobile_no", "email_id"],
		limit=cint(limit) or 20,
	)


@frappe.whitelist()
def customer_form_options(pos_profile: str | None = None) -> dict:
	require_till()
	groups = frappe.get_all("Customer Group", filters={"is_group": 0}, pluck="name", order_by="name")
	return {"customer_groups": groups, "default_group": groups[0] if groups else None}


@frappe.whitelist()
def price_cart(cart=None) -> dict:
	"""Return taxes and totals for the current cart without parking it."""
	require_till()
	data = parse_json(cart, {})
	check_profile(data.get("pos_profile"))
	doc = _build_invoice(data)
	payload = _invoice_payload(doc)
	_publish_display(data["pos_profile"], payload)
	return payload


def _opening_name(pos_profile: str | None = None) -> str | None:
	shift = _open_shift()
	if not shift:
		return None
	if pos_profile and shift.pos_profile != pos_profile:
		return shift.name
	return shift.name


def _load_sale(name: str, doctype: str | None = None):
	"""Load a till sale from the mode's doctype, or from either type if needed."""
	candidates = [doctype] if doctype else [get_sale_doctype(), "POS Invoice", "Sales Invoice"]
	seen = set()
	for dt in candidates:
		if not dt or dt in seen:
			continue
		seen.add(dt)
		if frappe.db.exists(dt, name):
			return frappe.get_doc(dt, name)
	frappe.throw(_("Sale {0} was not found.").format(name))


def _park_filters(pos_profile: str, device_id: str | None = None, doctype: str | None = None) -> dict:
	doctype = doctype or get_sale_doctype()
	filters = {"docstatus": 0, "pos_profile": pos_profile, "is_pos": 1}
	meta = frappe.get_meta(doctype)
	if meta.has_field("retail_parked"):
		filters["retail_parked"] = 1
	opening = _opening_name(pos_profile)
	if opening and meta.has_field("retail_opening_entry"):
		filters["retail_opening_entry"] = opening
	if device_id and meta.has_field("retail_device_id"):
		filters["retail_device_id"] = device_id
	return filters


@frappe.whitelist(methods=["POST"])
def park_sale(cart=None) -> dict:
	"""Save the cart as a draft of the POS Settings invoice type. Drafts never post stock or GL."""
	require_till()
	data = parse_json(cart, {})
	if not data.get("items"):
		frappe.throw(_("Add an item before parking the sale."))
	device_id = (data.get("device_id") or "").strip()
	if not device_id:
		frappe.throw(_("This browser could not be identified, so the sale cannot be parked."))
	shift = _open_shift()
	if not shift:
		frappe.throw(_("Open the register before parking a sale."))

	doc = _build_invoice(data, draft_name=data.get("name"))
	if doc.meta.has_field("retail_parked"):
		doc.retail_parked = 1
		doc.retail_device_id = device_id
		doc.retail_opening_entry = shift.name
		doc.retail_park_note = (data.get("park_note") or "").strip() or None
	doc.save()
	payload = _invoice_payload(doc)
	payload["park_note"] = doc.get("retail_park_note")
	_publish_display(data["pos_profile"], {"items": [], "grand_total": 0, "item_count": 0})
	return payload


@frappe.whitelist()
def list_parked(pos_profile: str, device_id: str | None = None) -> list[dict]:
	"""Parked sales for this browser and the current open shift only."""
	require_till()
	check_profile(pos_profile)
	if not device_id:
		return []
	doctype = get_sale_doctype()
	fields = ["name", "customer", "customer_name", "grand_total", "modified", "owner", "remarks"]
	meta = frappe.get_meta(doctype)
	if meta.has_field("retail_park_note"):
		fields.append("retail_park_note")
	rows = frappe.get_all(
		doctype,
		filters=_park_filters(pos_profile, device_id, doctype),
		fields=fields,
		order_by="modified desc",
		limit=50,
	)
	for row in rows:
		row["doctype"] = doctype
		items = frappe.get_all(
			item_doctype(doctype),
			filters={"parent": row.name},
			fields=["item_name", "qty", "amount"],
			order_by="idx asc",
		)
		row["items"] = items
		row["park_note"] = row.get("retail_park_note") or row.get("remarks")
		row["item_count"] = sum(flt(i.qty) for i in items)
	return rows


@frappe.whitelist()
def retrieve_sale(name: str, device_id: str | None = None, doctype: str | None = None) -> dict:
	require_till()
	doc = _load_sale(name, doctype)
	check_profile(doc.pos_profile)
	if cint(doc.docstatus) != 0:
		frappe.throw(_("Sale {0} is not parked.").format(name))
	if device_id and doc.meta.has_field("retail_device_id") and doc.retail_device_id != device_id:
		frappe.throw(_("This parked sale belongs to another register browser."))
	payload = _invoice_payload(doc)
	payload["park_note"] = doc.get("retail_park_note")
	payload["device_id"] = doc.get("retail_device_id")
	payload["doctype"] = doc.doctype
	_publish_display(doc.pos_profile, payload)
	return payload


@frappe.whitelist()
def count_parked_for_shift(pos_opening_entry: str) -> dict:
	"""Used by Open / Close to warn before a shift close deletes parked drafts."""
	require_till()
	opening = frappe.get_doc("POS Opening Entry", pos_opening_entry)
	check_profile(opening.pos_profile)
	count = 0
	for doctype in ("POS Invoice", "Sales Invoice"):
		filters = {"docstatus": 0, "pos_profile": opening.pos_profile, "is_pos": 1}
		meta = frappe.get_meta(doctype)
		if meta.has_field("retail_opening_entry"):
			filters["retail_opening_entry"] = pos_opening_entry
			filters["retail_parked"] = 1
		count += frappe.db.count(doctype, filters)
	return {"count": count, "pos_opening_entry": pos_opening_entry}


def delete_parked_for_shift(pos_opening_entry: str) -> int:
	"""Delete draft parked sales for a closed shift. Drafts have no stock or GL."""
	if not pos_opening_entry:
		return 0
	deleted = 0
	for doctype in ("POS Invoice", "Sales Invoice"):
		filters = {"docstatus": 0, "is_pos": 1}
		meta = frappe.get_meta(doctype)
		if meta.has_field("retail_opening_entry"):
			filters["retail_opening_entry"] = pos_opening_entry
			filters["retail_parked"] = 1
		else:
			opening = frappe.db.get_value("POS Opening Entry", pos_opening_entry, "pos_profile")
			filters["pos_profile"] = opening
		for name in frappe.get_all(doctype, filters=filters, pluck="name"):
			frappe.delete_doc(doctype, name, ignore_permissions=True, force=1)
			deleted += 1
	return deleted


def on_closing_submit(doc, method=None) -> None:
	if doc.get("pos_opening_entry"):
		delete_parked_for_shift(doc.pos_opening_entry)


@frappe.whitelist(methods=["POST"])
def discard_sale(name: str | None = None, device_id: str | None = None) -> dict:
	"""Clear a retrieved parked draft. Nothing is posted: drafts have no stock or GL."""
	require_till()
	if name:
		doc = _load_sale(name)
		check_profile(doc.pos_profile)
		if cint(doc.docstatus) != 0:
			frappe.throw(_("Only a draft sale can be discarded."))
		if device_id and doc.meta.has_field("retail_device_id") and doc.retail_device_id and doc.retail_device_id != device_id:
			frappe.throw(_("This parked sale belongs to another register browser."))
		doc.delete()
	return {"ok": True}


@frappe.whitelist(methods=["POST"])
def delete_parked(name: str) -> dict:
	require_till()
	doc = _load_sale(name)
	check_profile(doc.pos_profile)
	if cint(doc.docstatus) != 0:
		frappe.throw(_("Only a parked sale can be discarded."))
	doc.delete()
	return {"ok": True}


@frappe.whitelist()
def customer_pay_options(customer: str | None, pos_profile: str) -> dict:
	"""Loyalty, store credit and outstanding, for the customer-required Pay buttons."""
	require_till()
	profile = _profile_doc(pos_profile)
	if not customer or is_walk_in_customer(customer) or customer == _default_customer(profile):
		return {"has_customer": False}
	loyalty = None
	program = frappe.db.get_value("Customer", customer, "loyalty_program")
	if program:
		from erpnext.accounts.doctype.loyalty_program.loyalty_program import get_loyalty_program_details_with_points

		try:
			loyalty = get_loyalty_program_details_with_points(
				customer, program, company=profile.company, silent=True
			)
		except Exception:
			loyalty = {"loyalty_program": program}
	credit = get_till_credit(customer, pos_profile)
	outstanding = flt(
		frappe.db.sql(
			"""select sum(outstanding_amount) from `tabSales Invoice`
			where customer=%s and company=%s and docstatus=1 and outstanding_amount>0""",
			(customer, profile.company),
		)[0][0]
	)
	return {
		"has_customer": True,
		"customer": customer,
		"customer_name": frappe.db.get_value("Customer", customer, "customer_name"),
		"loyalty": loyalty,
		"store_credit": credit,
		"outstanding": outstanding,
	}


@frappe.whitelist(methods=["POST"])

def _clear_unapproved_card_payments(draft_name: str | None) -> None:
	"""Drop Helcim payment rows that have no approved transaction, and reset paid amount."""
	if not draft_name or not frappe.db.exists(get_sale_doctype(), draft_name):
		return
	doc = frappe.get_doc(get_sale_doctype(), draft_name)
	if cint(doc.docstatus) != 0:
		return
	kept = []
	changed = False
	for pay in doc.payments or []:
		mode = pay.mode_of_payment or ""
		if "helcim" in mode.lower() and flt(pay.amount) and not pay.get("helcim_transaction"):
			changed = True
			continue
		kept.append(pay)
	if not changed:
		return
	doc.payments = []
	for pay in kept:
		doc.append("payments", pay.as_dict())
	doc.paid_amount = sum(flt(p.amount) for p in doc.payments)
	doc.save()


def _assert_helcim_payments_approved(doc) -> None:
	for pay in doc.payments or []:
		if "helcim" not in (pay.mode_of_payment or "").lower() or not flt(pay.amount):
			continue
		txn = pay.get("helcim_transaction")
		status = frappe.db.get_value("Helcim Transaction", txn, "status") if txn else None
		if not txn or status != "Approved":
			frappe.throw(_("This Helcim payment has no approved transaction, so the sale cannot be submitted."))


@frappe.whitelist(methods=["POST"])
def take_payment(cart=None, tender=None) -> dict:
	"""Add one tender. Card modes go through the Helcim hook first."""
	require_till()
	data = parse_json(cart, {})
	tender = parse_json(tender, {})
	mode = tender.get("mode_of_payment")
	amount = money(tender.get("amount"))
	if not mode or amount <= 0:
		frappe.throw(_("Choose a payment method and an amount."))
	_assert_register_payments([{"mode_of_payment": mode, "amount": amount}], _profile_doc(data.get("pos_profile")))
	require_open_register(data.get("pos_profile"), data)

	priced = _build_invoice({**data, "payments": data.get("payments") or []})
	from retail_store.pos.line_pricing import require_item_prices

	require_item_prices(priced)
	left = remaining(priced.grand_total, data.get("payments") or [])
	profile = _profile_doc(data["pos_profile"])
	mode_type = frappe.db.get_value("Mode of Payment", mode, "type")
	is_cash = mode_type == "Cash" and "rounding" not in mode.lower()
	if not is_cash:
		amount = cap_non_cash(amount, left)

	card_reference = None
	if is_card_mode(mode, mode_type):
		result = charge_card(
			{
				"amount": amount,
				"currency": priced.currency,
				"pos_profile": profile.name,
				"mode_of_payment": mode,
				"customer": data.get("customer"),
			}
		) or {}
		if not result.get("processed") or not result.get("reference"):
			_clear_unapproved_card_payments(data.get("name"))
			frappe.throw(
				result.get("message")
				or _("The card payment was not approved. No payment was recorded.")
			)
		card_reference = result.get("reference")

	payments = list(data.get("payments") or [])
	row = {"mode_of_payment": mode, "amount": amount}
	if card_reference:
		row["reference_no"] = card_reference
	if tender.get("gift_card"):
		row["gift_card"] = tender.get("gift_card")
	payments.append(row)
	data["payments"] = payments
	doc = _build_invoice(data, draft_name=data.get("name"))
	doc.save()
	payload = _invoice_payload(doc)
	payload["settled"] = payload["remaining"] == 0
	_publish_display(data["pos_profile"], payload)
	return payload


@frappe.whitelist(methods=["POST"])
def submit_sale(cart=None, on_account: int | str = 0) -> dict:
	"""Submit a fully paid POS Invoice, or an on-account Sales Invoice."""
	require_till()
	data = parse_json(cart, {})
	require_open_register(data.get("pos_profile"), data)

	if cint(on_account):
		return _submit_on_account(data)

	doc = _build_invoice(data, draft_name=data.get("name"))
	from retail_store.pos.line_pricing import require_item_prices

	require_item_prices(doc)
	payload = _invoice_payload(doc)
	if payload["remaining"] > 0.009:
		frappe.throw(_("The sale still has {0} unpaid.").format(payload["remaining"]))
	# POS Invoice wants a payment row for every profile mode; missing modes stay 0.
	have = {p.mode_of_payment for p in doc.payments}
	for mode in _profile_doc(data["pos_profile"]).payments:
		if mode.mode_of_payment not in have:
			doc.append("payments", {"mode_of_payment": mode.mode_of_payment, "amount": 0})
	_assert_helcim_payments_approved(doc)
	from retail_store.pos.helcim import assert_card_attempts_settled

	assert_card_attempts_settled(data, doc)
	doc.save()
	doc.submit()
	result = _invoice_payload(doc)
	result["submitted"] = True
	_publish_display(data["pos_profile"], {"items": [], "grand_total": 0, "item_count": 0, "customer_name": None})
	return result


def _submit_on_account(data: dict) -> dict:
	"""Unpaid or partly paid sale against a named customer.

	POS Invoice must be fully paid, so on-account sales are standard Sales
	Invoices with is_pos = 0. Any tenders already taken are kept as payments
	and the rest stays outstanding on the customer.
	"""
	profile = _profile_doc(data["pos_profile"])
	customer = data.get("customer")
	if not customer or customer == _default_customer(profile) or is_walk_in_customer(customer):
		frappe.throw(_("Add a customer before putting a sale on account."))

	invoice = frappe.new_doc("Sales Invoice")
	invoice.customer = customer
	invoice.customer_group = frappe.db.get_value("Customer", customer, "customer_group") or invoice.customer_group
	invoice.company = profile.company
	invoice.is_pos = 0
	invoice.update_stock = 1
	invoice.set_warehouse = profile.warehouse
	invoice.selling_price_list = profile.selling_price_list
	invoice.remarks = (data.get("remarks") or "").strip() or None
	if data.get("additional_discount_percentage"):
		invoice.additional_discount_percentage = flt(data.get("additional_discount_percentage"))
	elif data.get("discount_amount"):
		invoice.discount_amount = flt(data.get("discount_amount"))
	for row in data.get("items") or []:
		invoice.append(
			"items",
			{
				"item_code": row.get("item_code"),
				"qty": flt(row.get("qty") or 1),
				"rate": flt(row.get("rate")) if row.get("rate") not in (None, "") else None,
				"warehouse": profile.warehouse,
			},
		)
	if "taxes_and_charges" in data:
		invoice.taxes_and_charges = data.get("taxes_and_charges") or None
	elif profile.taxes_and_charges:
		invoice.taxes_and_charges = profile.taxes_and_charges
	from retail_store.pos.line_pricing import apply_lines, prepare_lines, require_item_prices

	line_prices = prepare_lines(invoice, data, profile)
	for item, values in line_prices:
		item.price_list_rate = values["price_list_rate"]
	invoice.set_missing_values()
	apply_lines(line_prices)
	if not invoice.taxes_and_charges:
		invoice.taxes = []
	invoice.calculate_taxes_and_totals()
	require_item_prices(invoice, profile)
	invoice.flags.retail_cart = data
	from retail_store.pos.manual_sale_discount import apply_manual_sale_discount
	invoice.flags.retail_cart = data
	apply_manual_sale_discount(invoice, data)
	validate_discount(invoice, force=True)
	from retail_store.pos.line_pricing import write_line_discount_log
	from retail_store.pos.register_discounts import ensure_manual_discount_logged, write_discount_log

	if line_prices:
		ensure_manual_discount_logged(data)
		write_discount_log(invoice, data)
		write_line_discount_log(invoice, data, line_prices)
	invoice.flags.retail_line_prices = line_prices
	for pay in data.get("payments") or []:
		if flt(pay.get("amount")):
			invoice.append("payments", {"mode_of_payment": pay["mode_of_payment"], "amount": flt(pay["amount"])})
			invoice.is_pos = 1  # keep payment rows; outstanding still allowed on Sales Invoice
	# Sales Invoice with is_pos=1 requires full payment. Keep is_pos off and
	# post partial tenders as a Payment Entry after submit instead.
	invoice.is_pos = 0
	invoice.payments = []
	invoice.insert()
	invoice.submit()

	for pay in data.get("payments") or []:
		if flt(pay.get("amount")):
			_receive_against_invoice(invoice, pay)

	if data.get("name"):
		try:
			draft = _load_sale(data["name"])
		except Exception:
			draft = None
		if draft and cint(draft.docstatus) == 0:
			draft.delete()

	return {
		"name": invoice.name,
		"doctype": "Sales Invoice",
		"grand_total": invoice.grand_total,
		"outstanding_amount": invoice.outstanding_amount,
		"submitted": True,
		"on_account": True,
	}


def _receive_against_invoice(invoice, pay) -> None:
	from erpnext.accounts.doctype.payment_entry.payment_entry import get_payment_entry

	pe = get_payment_entry("Sales Invoice", invoice.name, party_amount=flt(pay["amount"]))
	pe.mode_of_payment = pay["mode_of_payment"]
	pe.reference_no = invoice.name
	pe.reference_date = today()
	pe.insert()
	pe.submit()


def _history_status(row) -> str:
	if cint(row.get("is_return")):
		return "Returned"
	status = row.get("status") or ""
	if status in ("Return", "Credit Note Issued"):
		return "Returned"
	if flt(row.get("outstanding_amount")) > 0:
		return "Unpaid"
	if row.get("doctype") == "Sales Invoice" and not cint(row.get("is_pos")):
		if status in ("Unpaid", "Overdue", "Partly Paid"):
			return status
		if not cint(row.get("update_stock")):
			return "Delivery, unfulfilled"
	return "Completed"


@frappe.whitelist()
def sales_history(filters=None, start: int = 0, limit: int = 10) -> dict:
	"""Sales history across POS Invoices and Sales Invoices (including webshop)."""
	require_till()
	filters = parse_json(filters, {}) or {}
	start = cint(start)
	limit = cint(limit) or 10

	def match(row) -> bool:
		if filters.get("from_date") and str(row.posting_date) < str(filters["from_date"]):
			return False
		if filters.get("to_date") and str(row.posting_date) > str(filters["to_date"]):
			return False
		if filters.get("from_time") and str(row.posting_time or "") < str(filters["from_time"]):
			return False
		if filters.get("to_time") and str(row.posting_time or "") > str(filters["to_time"]):
			return False
		if filters.get("customer"):
			blob = f"{row.get('customer') or ''} {row.get('customer_name') or ''}".lower()
			if filters["customer"].lower() not in blob:
				return False
		if filters.get("receipt_or_note"):
			blob = f"{row.name} {row.get('remarks') or ''}".lower()
			if filters["receipt_or_note"].lower() not in blob:
				return False
		if filters.get("pos_profile") and row.get("pos_profile") != filters["pos_profile"]:
			return False
		if filters.get("warehouse") and row.get("set_warehouse") not in (filters["warehouse"], None):
			if row.get("set_warehouse") != filters["warehouse"]:
				return False
		if filters.get("sold_by") and filters["sold_by"] not in (row.get("owner") or ""):
			return False
		if filters.get("status") and _history_status(row).lower() != str(filters["status"]).strip().lower():
			return False
		return True

	pos_fields = [
		"name", "customer", "customer_name", "grand_total", "posting_date", "posting_time",
		"status", "owner", "remarks", "pos_profile", "set_warehouse", "is_return", "outstanding_amount",
		"net_total", "total_taxes_and_charges",
	]
	si_fields = pos_fields + ["is_pos", "update_stock", "is_consolidated", "is_created_using_pos"] + (["retail_exchange_ref"] if frappe.db.has_column("Sales Invoice", "retail_exchange_ref") else [])
	rows = []
	for row in frappe.get_all("POS Invoice", filters={"docstatus": 1}, fields=pos_fields, order_by="creation desc", limit=2000):
		row["doctype"] = "POS Invoice"
		if match(row):
			rows.append(row)
	for row in frappe.get_all(
		"Sales Invoice",
		filters={"docstatus": 1},
		fields=si_fields,
		order_by="creation desc",
		limit=2000,
	):
		# POS Invoice mode consolidates till sales into a Sales Invoice. Skip that
		# merge so the POS Invoices are not counted twice. Sales Invoice mode
		# sales have is_created_using_pos and are listed here.
		if cint(row.get("is_consolidated")):
			continue
		if cint(row.get("is_pos")) and not cint(row.get("is_created_using_pos")):
			continue
		row["doctype"] = "Sales Invoice"
		if match(row):
			rows.append(row)

	if filters.get("payment_method"):
		kept = []
		for row in rows:
			child = "Sales Invoice Payment"
			paid = frappe.get_all(
				child,
				filters={"parent": row.name, "parenttype": row.doctype, "mode_of_payment": filters["payment_method"]},
			)
			if paid:
				kept.append(row)
		rows = kept

	rows.sort(key=lambda r: (str(r.get("posting_date") or ""), str(r.get("posting_time") or "").split(".")[0].zfill(8), r.name), reverse=True)
	total = len(rows)
	page = rows[start : start + limit]
	for row in page:
		row["status_label"] = _history_status(row)
		row["email"] = frappe.db.get_value("Customer", row.customer, "email_id") if row.customer else None
		row["phone"] = frappe.db.get_value("Customer", row.customer, "mobile_no") if row.customer else None
		row["outlet"] = None
		row["exchange_ref"] = row.get("retail_exchange_ref")
		if row.get("set_warehouse"):
			row["outlet"] = frappe.db.get_value("Store Outlets", {"warehouse": row.set_warehouse}, "name")

		row["items"] = frappe.get_all(
			"POS Invoice Item" if row.doctype == "POS Invoice" else "Sales Invoice Item",
			filters={"parent": row.name},
			fields=["item_code", "item_name", "qty", "rate", "amount", "price_list_rate", "discount_percentage", "discount_amount"]
			+ (["retail_line_note"] if frappe.db.has_column("Sales Invoice Item" if row.doctype == "Sales Invoice" else "POS Invoice Item", "retail_line_note") else []),
		)
		row["payments"] = frappe.get_all(
			"Sales Invoice Payment",
			filters={"parent": row.name, "parenttype": row.doctype},
			fields=["mode_of_payment", "amount"],
		)
	for row in page:
		row["posting_time"] = str(row.get("posting_time") or "").split(".")[0]
	registers = sorted({r.get("pos_profile") for r in rows if r.get("pos_profile")})
	sold_by = sorted({r.get("owner") for r in rows if r.get("owner")})
	warehouses = sorted({r.get("set_warehouse") for r in rows if r.get("set_warehouse")})
	payment_methods = [m.name for m in frappe.get_all("Mode of Payment", filters={"enabled": 1}, fields=["name"], order_by="name")]
	return {
		"rows": page,
		"total": total,
		"start": start,
		"limit": limit,
		"registers": registers,
		"sold_by": sold_by,
		"warehouses": warehouses,
		"payment_methods": payment_methods,
		"date_format": frappe.db.get_single_value("System Settings", "date_format") or "yyyy-mm-dd",
	}


@frappe.whitelist()
def export_sales_history(filters=None) -> dict:
	require_till()
	data = sales_history(filters=filters, start=0, limit=5000)
	import csv
	import io

	buf = io.StringIO()
	writer = csv.writer(buf)
	writer.writerow(["Receipt", "Date", "Time", "Customer", "Sold by", "Note", "Sale total", "Status"])
	for row in data["rows"]:
		writer.writerow([
			row.name, row.posting_date, row.posting_time, row.customer_name, row.owner,
			row.remarks or "", row.grand_total, row.status_label,
		])
	return {"filename": "sales-history.csv", "csv": buf.getvalue()}


@frappe.whitelist(methods=["POST"])
def process_return(doctype: str, name: str, pos_profile: str) -> dict:
	"""Create a standard ERPNext return (is_return, return_against) as a draft for the cashier to pay out."""
	require_till()
	check_profile(pos_profile)
	if doctype not in ("POS Invoice", "Sales Invoice"):
		frappe.throw(_("Choose a POS Invoice or Sales Invoice."))
	original = frappe.get_doc(doctype, name)
	reason = None
	if not original.get("is_backfilled_sale"):
		reason = return_block_reason(
			is_return=original.get("is_return"),
			grand_total=original.get("grand_total"),
			fully_returned=_is_fully_returned(original),
		)
	if reason:
		frappe.throw(_(reason))
	try:
		if doctype == "POS Invoice":
			from erpnext.accounts.doctype.pos_invoice.pos_invoice import make_sales_return
		else:
			from erpnext.accounts.doctype.sales_invoice.sales_invoice import make_sales_return
	except ImportError:
		from erpnext.accounts.doctype.sales_invoice.sales_invoice import make_sales_return
	ret = make_sales_return(name)
	ret.is_pos = 1
	ret.pos_profile = pos_profile
	from retail_store.pos.invoice_mode import mark_pos_sale

	mark_pos_sale(ret, _opening_name(pos_profile))
	if ret.doctype == "Sales Invoice" and ret.meta.has_field("is_created_using_pos"):
		ret.is_created_using_pos = 1
	ret.insert()
	return {"doctype": ret.doctype, "name": ret.name, "grand_total": ret.grand_total}


@frappe.whitelist()
def get_customer_display(pos_profile: str) -> dict:
	require_till()
	check_profile(pos_profile)
	return frappe.cache().get_value(f"{DISPLAY_KEY}:{pos_profile}") or {
		"items": [],
		"grand_total": 0,
		"item_count": 0,
	}


@frappe.whitelist()
def apply_coupon(cart=None, coupon_code: str | None = None) -> dict:
	require_till()
	data = parse_json(cart, {})
	code = (coupon_code or data.get("coupon_code") or "").strip()
	if not code:
		frappe.throw(_("Enter a promo code."))
	coupon = _coupon_doc(code)
	_validate_coupon(coupon)
	if coupon.get("pricing_rule"):
		from retail_store.pos.discounts import (
			discount_is_subject_to_role_limit,
			discount_limit_message,
			get_discount_limit,
		)

		percent = flt(frappe.db.get_value("Pricing Rule", coupon.pricing_rule, "discount_percentage"))
		if discount_is_subject_to_role_limit("promotion"):
			limit = get_discount_limit()
			if limit is not None and percent and percent > limit + 0.01:
				frappe.throw(discount_limit_message(limit, "promotion"), title=_("Manager needed"))
	data["coupon_code"] = coupon.coupon_code or coupon.name
	data["pricing_rule"] = coupon.get("pricing_rule")
	payload = price_cart(data)
	applied = flt(payload.get("discount_amount"))
	for row in payload.get("items") or []:
		applied += flt(row.get("discount_percentage"))
	if applied <= 0:
		frappe.throw(_("This coupon doesn't apply to the items in this sale."))
	return payload


def _coupon_doc(code: str):
	name = code if frappe.db.exists("Coupon Code", code) else frappe.db.get_value(
		"Coupon Code", {"coupon_code": code}, "name"
	)
	if not name:
		frappe.throw(_("Promo code {0} was not found.").format(code), title=_("Invalid promo code"))
	return frappe.get_doc("Coupon Code", name)


def _validate_coupon(coupon) -> None:
	from frappe.utils import getdate, nowdate

	today_d = getdate(nowdate())
	if coupon.get("valid_from") and getdate(coupon.valid_from) > today_d:
		frappe.throw(_("Promo code {0} is not active yet.").format(coupon.coupon_code or coupon.name), title=_("Invalid promo code"))
	if coupon.get("valid_upto") and getdate(coupon.valid_upto) < today_d:
		frappe.throw(_("Promo code {0} has expired.").format(coupon.coupon_code or coupon.name), title=_("Expired promo code"))
	if cint(coupon.get("maximum_use")) and cint(coupon.get("used")) >= cint(coupon.maximum_use):
		frappe.throw(_("Promo code {0} has already been used the maximum number of times.").format(coupon.coupon_code or coupon.name))
	if coupon.get("pricing_rule") and cint(frappe.db.get_value("Pricing Rule", coupon.pricing_rule, "disable")):
		frappe.throw(_("The promotion for {0} is disabled.").format(coupon.coupon_code or coupon.name))


@frappe.whitelist()
def get_cash_due(grand_total, currency: str | None = None) -> dict:
	require_till()
	from retail_store.pos.cash_rounding import rounding_preview

	return rounding_preview(grand_total, currency or "CAD")


@frappe.whitelist()
def get_tax_templates(pos_profile: str) -> list[dict]:
	require_till()
	profile = _profile_doc(pos_profile)
	return list_tax_templates(profile.company)

@frappe.whitelist(methods=["POST"])
def email_receipt(invoice: str, email: str | None = None, customer: str | None = None) -> dict:
	"""Email the submitted receipt using the Retail POS Receipt print format."""
	require_till()
	doc = _load_sale(invoice)
	if cint(doc.docstatus) != 1:
		frappe.throw(_("The sale must be submitted before its receipt can be emailed."))
	recipient = (email or "").strip()
	if not recipient and customer:
		recipient = frappe.db.get_value("Customer", customer, "email_id") or ""
	if not recipient and doc.customer:
		recipient = frappe.db.get_value("Customer", doc.customer, "email_id") or ""
	if not recipient or "@" not in recipient:
		frappe.throw(_("Add an email address to send the receipt."))
	fmt = "Retail POS Receipt Sales Invoice" if doc.doctype == "Sales Invoice" else "Retail POS Receipt"
	html = frappe.get_print(doc.doctype, doc.name, print_format=fmt)
	frappe.sendmail(
		recipients=[recipient],
		subject=_("Your receipt {0}").format(doc.name),
		message=html,
		reference_doctype=doc.doctype,
		reference_name=doc.name,
	)
	return {"sent": True, "email": recipient, "invoice": doc.name}

