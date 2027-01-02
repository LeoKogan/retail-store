"""Web register APIs: search, cart, park / retrieve, pay, history, display.

Every sale is a Sales Invoice, the same as on the desk till (POS Settings > Invoice Type),
so consignor credit, sales goals, commissions and store credit treat both alike. A parked
sale is a draft Sales Invoice.
Open / close reuse retail_store.pos.cash. Cash in / out reuse till_cash.
Taxes come from the POS Profile's Sales Taxes and Charges Template.
"""

from __future__ import annotations

import frappe
from frappe import _
from frappe.utils import cint, flt, today

from retail_store.pos.access import allow_add_product, check_profile, parse_json, require_till
from retail_store.pos.cash import _profile_modes, list_pos_profiles
from retail_store.pos.cash_rounding import apply_cash_rounding, rounding_preview
from retail_store.pos.discounts import get_discount_limit, manager_can_give_larger_discount
from retail_store.site_branding import customer_defaults
from retail_store.pos.discounts import validate_invoice as validate_discount
from retail_store.pos.gift_card_sales import FIELD as GIFT_CARD_FIELD, can_sell, get_gift_card_item, prepare_cart, prepare_rows
from retail_store.pos.gift_card_sales import validate_invoice as validate_gift_cards
from retail_store.pos.gift_cards import get_expired_mode, get_mode_of_payment as gift_card_mode
from retail_store.pos.exchange import EXCHANGE_MODE, clearing_of, check_returnable, quantities_left
from retail_store.pos.helcim import (
	assert_no_live_card_attempt,
	assert_no_open_card_attempts,
	card_off_reason,
	chosen_card_mode,
	has_live_card_attempt,
	is_card_mode,
	timeout_seconds,
)
from retail_store.pos.line_pricing import require_item_prices
from retail_store.pos.opening_status import opening_status, require_current_opening
from retail_store.pos.item_search import find_exact, find_items
from retail_store.pos.pay_buttons import arrange, is_cheque
from retail_store.pos.payments import cap_non_cash, change_due, money, remaining
from retail_store.pos.pictures import get_images, get_images_of
from retail_store.pos.stock import stock_left, with_stock_left
from retail_store.pos.tenders import check_payments, is_accepted, is_drawer_cash, receive_cash
from retail_store.store_credit import get_mode_of_payment as store_credit_mode
from retail_store.store_credit import get_till_credit, is_walk_in_customer

DISPLAY_KEY = "retail_web_pos_display"
SALE = "Sales Invoice"


def _open_shift(user: str | None = None, pos_profile: str | None = None):
	"""Open POS Opening Entry for this cashier, or for their profile if another user opened it.

	Shared register opening, as on the PR 22 register: a cashier can sell on a register
	that a colleague opened, instead of being told to open it again.
	"""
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


def _preferred_profile(profiles: list[str], shift) -> str | None:
	"""The open register, else the person's default one, else the first they may use."""
	if shift:
		return shift.pos_profile
	if not profiles:
		return None
	default = frappe.db.get_value(
		"POS Profile User", {"user": frappe.session.user, "default": 1, "parent": ["in", profiles]}, "parent"
	)
	return default or profiles[0]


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


def _serialize_item(item_code: str, profile) -> dict:
	item = frappe.db.get_value(
		"Item",
		item_code,
		["name", "item_code", "item_name", "stock_uom", "image", "variant_of", "disabled", "is_sales_item", "has_batch_no", "has_serial_no"],
		as_dict=True,
	)
	if not item:
		frappe.throw(_("Item {0} was not found.").format(item_code))
	rate = _item_price(item.item_code, profile.selling_price_list)
	return {
		"item_code": item.item_code,
		"item_name": item.item_name,
		"stock_uom": item.stock_uom,
		"image": get_images([item])[item.name],
		"rate": rate,
		"open_price": rate <= 0,  # the cashier types the price
		"is_gift_card": item.item_code == get_gift_card_item(),
		# None: a product that ERPNext doesn't count, such as a service.
		"stock_left": stock_left([item.name], profile.warehouse).get(item.name.lower()),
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


def _publish_display(pos_profile: str, payload: dict, sale_key: str | None = None) -> None:
	from retail_store.pos.customer_join import forget

	shown = _with_display_details(payload, sale_key)
	if not shown["can_join"]:
		forget(pos_profile, sale_key)  # the register has the customer, or can't take one any more
	frappe.cache().set_value(f"{DISPLAY_KEY}:{pos_profile}", shown)


def _with_display_details(payload: dict, sale_key: str | None = None) -> dict:
	"""The sale with each product's picture and the discount's name, for the customer's screen."""
	images = get_images_of(row["item_code"] for row in payload.get("items") or [])
	# A line can hold the SKU in other letter case than the product does.
	images = {code.lower(): image for code, image in images.items()}
	rule = payload.get("pricing_rule")
	from retail_store.pos.customer_join import display_customer

	return {
		**payload,
		**display_customer(payload, sale_key),
		"items": [{**row, "image": images.get(row["item_code"].lower())} for row in payload.get("items") or []],
		"discount_title": (frappe.db.get_value("Pricing Rule", rule, "title") or rule) if rule else None,
	}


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


def _line_promotion(row) -> str:
	"""The names of the Pricing Rules that lowered this line's price."""
	flags = getattr(row, "flags", None)
	if flags is not None and flags.get("retail_price_by_hand"):
		return ""
	if flt(row.get("rate")) >= flt(row.get("price_list_rate")):
		return ""
	rules = parse_json(row.get("pricing_rules"), []) or []
	return ", ".join(frappe.get_cached_value("Pricing Rule", rule, "title") or rule for rule in rules)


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
				"is_free_item": cint(row.get("is_free_item")),
				"promotion_title": _line_promotion(row),
				"gift_card": row.get(GIFT_CARD_FIELD),
				"amount": row.amount,
			}
		)
	display_discount, taxes = _display_pricing(doc)
	payments = [
		{
			"mode_of_payment": p.mode_of_payment,
			"amount": p.amount,
			"gift_card": p.get("gift_card"),
			"helcim_transaction": p.get("helcim_transaction"),
			"reference_no": p.get("reference_no"),
		}
		for p in (doc.payments or [])
		if flt(p.amount) and p.mode_of_payment != EXCHANGE_MODE
	]
	returned = clearing_of(doc)
	payable = money(flt(doc.grand_total) - flt(doc.write_off_amount))  # less the cents rounded off for cash
	due = money(payable - returned)
	return {
		"name": doc.name,
		"doctype": doc.doctype,
		"posting_date": str(doc.posting_date) if doc.get("posting_date") else None,
		"posting_time": str(doc.posting_time) if doc.get("posting_time") is not None else None,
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
		# A typed discount beside a picked one is in the products' prices, see manual_sale_discount.py.
		"typed_on_products": bool(
			flt(doc.get("retail_manual_discount_percentage")) or flt(doc.get("retail_manual_discount_amount"))
		),
		"additional_discount_percentage": doc.additional_discount_percentage,
		# The page works with the code on the coupon, the invoice with the coupon's name.
		"coupon_code": doc.get("coupon_code")
		and (frappe.db.get_value("Coupon Code", doc.coupon_code, "coupon_code") or doc.coupon_code),
		"pricing_rule": doc.get("retail_pricing_rule"),
		"discount_log": doc.get("retail_discount_log"),
		"remarks": doc.remarks,
		"taxes_and_charges": doc.taxes_and_charges,
		"item_count": sum(flt(i["qty"]) for i in items),
		"remaining": remaining(due, payments),
		"change": change_due(due, payments),
		"docstatus": doc.docstatus,
		"payable": payable,
		"rounding_adjustment": money(payable - flt(doc.grand_total)),
		"exchange_credit": returned,
	}


def _build_invoice(data: dict, draft_name: str | None = None):
	profile = _profile_doc(data["pos_profile"])
	prepare_cart(data, profile.company)
	if draft_name:
		doc = _get_draft(draft_name)
		doc.items = []
		doc.taxes = []
		doc.payments = []
	else:
		doc = frappe.new_doc(SALE)

	customer = data.get("customer") or _default_customer(profile)
	if not customer:
		frappe.throw(_("Set a walk-in Customer on the POS Profile, or add a customer to the sale."))

	doc.customer = customer
	# A saved sale can get another customer, and ERPNext only fills in a name that is missing.
	doc.customer_name = frappe.db.get_value("Customer", customer, "customer_name")
	doc.customer_group = frappe.db.get_value("Customer", customer, "customer_group")
	doc.company = profile.company
	doc.pos_profile = profile.name
	doc.is_pos = 1
	doc.is_created_using_pos = 1
	doc.retail_web_register = 1
	doc.disable_rounded_total = 1  # only cash is rounded, see cash_rounding.py
	doc.update_stock = 1
	doc.set_warehouse = profile.warehouse
	doc.selling_price_list = profile.selling_price_list
	doc.currency = profile.currency or frappe.get_cached_value("Company", profile.company, "default_currency")
	doc.posting_date = today()
	doc.remarks = (data.get("remarks") or "").strip() or None
	if data.get("coupon_code") and doc.meta.has_field("coupon_code"):
		from retail_store.pos.register_discounts import coupon_document

		doc.coupon_code = coupon_document(data.get("coupon_code"))
		if not doc.coupon_code:
			frappe.throw(_("Promo code {0} was not found.").format(data.get("coupon_code")), title=_("Invalid promo code"))
	from retail_store.pos.line_pricing import (
		apply_lines,
		check_cart_discounts,
		prepare_lines,
		write_line_discount_log,
	)
	from retail_store.pos.manual_sale_discount import apply_manual_sale_discount
	from retail_store.pos.register_discounts import (
		ensure_manual_discount_logged,
		keep_choices_manual,
		keep_manual_beside_coupon,
		validate_selected_discount,
		write_discount_log,
	)

	check_cart_discounts(data, profile)
	ensure_manual_discount_logged(data)
	write_discount_log(doc, data)
	keep_manual_beside_coupon(data)
	keep_choices_manual()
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
				"retail_line_note": (row.get("note") or "").strip() or None,
				GIFT_CARD_FIELD: row.get("gift_card"),
			},
		)

	if not doc.items:
		frappe.throw(_("Add at least one item."))

	# Every sale has the register's tax. The cart can't change or remove it.
	doc.taxes_and_charges = profile.taxes_and_charges or None

	# The price list gives an item's price. A line the cashier changed, or an item without a
	# price, uses the cart's values, checked in line_pricing.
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
	prepare_rows(doc)
	doc.calculate_taxes_and_totals()
	if not doc.ignore_pricing_rule:
		from erpnext.accounts.doctype.pricing_rule.utils import apply_pricing_rule_on_transaction

		apply_pricing_rule_on_transaction(doc)
		apply_lines(line_prices)
		doc.calculate_taxes_and_totals()

	# Saving fills in the lines again, so the before_validate hook restores these prices.
	doc.flags.retail_line_pricing = True
	doc.flags.retail_cart = data
	doc.flags.retail_line_prices = line_prices
	write_line_discount_log(doc, data, line_prices)
	validate_selected_discount(doc)
	apply_manual_sale_discount(doc, data)
	validate_discount(doc)

	validate_gift_cards(doc)
	_refuse_hidden_modes(data.get("payments"), profile)
	_set_payments(doc, data.get("payments"), _exchange_credit(data))
	return doc


def _exchange_credit(data: dict) -> float:
	if not data.get("exchange"):
		return 0.0
	from retail_store.pos.exchange import build_return, credit_of, ensure_exchange_clearing

	doc = build_return(data["exchange"], data["pos_profile"])[1]
	ensure_exchange_clearing(doc.company)
	return credit_of(doc)


def _refuse_hidden_modes(payments, profile) -> None:
	for pay in payments or []:
		mode = pay.get("mode_of_payment")
		if mode and flt(pay.get("amount")) and _mode_hidden(profile, mode):
			frappe.throw(_("{0} is hidden on this till and cannot be used for a new payment.").format(mode))


def _set_payments(doc, payments, exchange_credit=0) -> None:
	check_payments(payments, invoice=doc.get("name"))
	rows = {row.mode_of_payment: row for row in doc.payments}  # the methods of the POS Profile
	for row in doc.payments:
		row.amount = 0
	for pay in payments or []:
		mode, amount = pay.get("mode_of_payment"), money(pay.get("amount"))
		if not mode or not amount:
			continue
		row = rows.get(mode)
		if row is None:
			frappe.throw(_("{0} is not a payment method of this register.").format(mode))
		if row.amount and (row.get("gift_card") or pay.get("gift_card")):
			# A second gift card needs a row of its own.
			row = doc.append("payments", {"mode_of_payment": mode, "account": row.account, "type": row.type})
		row.amount = money(flt(row.amount) + amount)
		row.gift_card = pay.get("gift_card")
		row.helcim_transaction = pay.get("helcim_transaction")
		row.reference_no = pay.get("reference_no")
	if exchange_credit:
		# What the customer gets back for the returned items pays for these first.
		doc.append(
			"payments",
			{"mode_of_payment": EXCHANGE_MODE, "amount": min(exchange_credit, money(doc.grand_total))},
		)
	apply_cash_rounding(doc)
	doc.calculate_taxes_and_totals()


def _get_draft(name: str):
	"""A sale that the web register saved and that isn't finished."""
	doc = frappe.get_doc(SALE, name)
	check_profile(doc.pos_profile)
	if cint(doc.docstatus) != 0 or not cint(doc.get("retail_web_register")):
		from retail_store.pos.helcim import is_legacy_card_draft
		if not is_legacy_card_draft(doc):
			frappe.throw(_("Sale {0} is no longer a draft of the web register.").format(name))
	return doc


def _hold(doc, shift, device_id=None) -> None:
	"""Tie a draft to this shift and browser, so it can be continued or cleared at closing."""
	cart = {key: value for key, value in (doc.flags.retail_cart or {}).items() if key not in ("payments", "name")}
	doc.retail_cart = frappe.as_json(cart, indent=None)
	doc.retail_parked = 1
	doc.retail_device_id = device_id or doc.get("retail_device_id")
	doc.retail_opening_entry = shift.name


def _need_shift(pos_profile):
	shift = _open_shift(pos_profile=pos_profile)
	message = sale_opening_error(shift, pos_profile)
	if message:
		frappe.throw(_(message))
	require_current_opening(pos_profile, shift, shift_loaded=True)
	return shift


def sale_opening_error(shift, pos_profile: str | None) -> str | None:
	"""Why a sale must be refused, or None when this cashier has the register open."""
	if not shift:
		return "Open the register before taking a payment."
	if shift.get("pos_profile") != pos_profile:
		return (
			f"Open the register for {pos_profile} before taking a payment. "
			f"Your open register is {shift.get('pos_profile')}."
		)
	return None


def _choose_register(profiles: list[str], pos_profile: str | None = None, opening: str | None = None):
	"""The shift and register to work on, and whether the person has to choose one first.

	Someone's own open register always wins, because ERPNext allows one open register per
	person. With several registers to use, there is no guess: the page asks. `opening` is the
	opening the browser chose earlier, and that choice ends when the opening does.
	"""
	own = frappe.db.get_value(
		"POS Opening Entry", {"user": frappe.session.user, "status": "Open", "docstatus": 1}, "pos_profile"
	)
	if own or len(profiles) < 2:
		shift = _open_shift(pos_profile=own)
		return shift, _preferred_profile(profiles, shift), False
	if pos_profile not in profiles:
		return None, None, True
	shift = _open_shift(pos_profile=pos_profile)
	if opening and (not shift or shift.name != opening):
		return None, None, True
	return shift, pos_profile, False


def _register_choices(profiles: list[str]) -> list[dict]:
	"""The registers a person may use, with their store and who has each one open."""
	stores = {
		row.warehouse: row.name
		for row in frappe.get_all("Store Outlets", filters={"warehouse": ["is", "set"]}, fields=["name", "warehouse"])
	}
	warehouses = dict(
		frappe.get_all("POS Profile", filters={"name": ["in", profiles]}, fields=["name", "warehouse"], as_list=True)
	)
	opened = {
		row.pos_profile: row
		for row in frappe.get_all(
			"POS Opening Entry",
			filters={"pos_profile": ["in", profiles], "status": "Open", "docstatus": 1},
			fields=["pos_profile", "user", "period_start_date"],
			order_by="period_start_date asc",
		)
	}
	choices = []
	for name in profiles:
		row = opened.get(name)
		choices.append(
			{
				"name": name,
				"store": stores.get(warehouses.get(name)),
				"open": bool(row),
				"opened_by": frappe.utils.get_fullname(row.user) if row else None,
				"opened_at": str(row.period_start_date) if row else None,
			}
		)
	return sorted(choices, key=lambda row: (row["store"] or "", row["name"]))


@frappe.whitelist()
def get_boot(pos_profile: str | None = None, opening: str | None = None) -> dict:
	require_till()
	profiles = list_pos_profiles()
	shift, pos_profile, choose = _choose_register(profiles, pos_profile, opening)
	context = {
		"choose_register": choose,
		"registers": _register_choices(profiles) if choose else [],
		"can_change_register": len(profiles) > 1
		and not choose
		and (not shift or shift.user != frappe.session.user),
		"opening_status": opening_status(shift, pos_profile),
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
		"customer_address_defaults": customer_defaults(pos_profile),
		"discount_manager_override": manager_can_give_larger_discount(),
		"date_format": frappe.db.get_single_value("System Settings", "date_format") or "yyyy-mm-dd",
		"time_zone": frappe.utils.get_system_timezone(),
		"helcim_timeout_seconds": timeout_seconds(),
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
				"sells_gift_cards": can_sell(company),
			}
		)
		if shift:
			context["opening"] = shift
	return context


def _payment_modes(profile) -> list[dict]:
	modes = _profile_modes(profile.name)
	gift = gift_card_mode()
	expired = get_expired_mode()
	credit = store_credit_mode()
	for mode in modes:
		mode["hidden"] = _mode_hidden(profile, mode["mode_of_payment"])
		mode["accepted"] = is_accepted(mode["mode_of_payment"])
		mode["is_card"] = is_card_mode(mode["mode_of_payment"])
		mode["is_gift_card"] = mode["mode_of_payment"] == gift
		mode["is_expired_gift_card"] = mode["mode_of_payment"] == expired
		mode["is_store_credit"] = mode["mode_of_payment"] == credit
		mode["needs_customer"] = mode["is_store_credit"]
	arrange(modes, chosen_card_mode())
	for mode in modes:
		if mode["card_off"]:
			mode["off_reason"] = card_off_reason(mode["mode_of_payment"])
	return modes


def _mode_hidden(profile, mode_of_payment: str) -> bool:
	"""Clover stays on the profile for historical sales but is hidden on the till."""
	if is_cheque(mode_of_payment):
		return True
	hidden = (profile.get("retail_hidden_payment_modes") or "") if hasattr(profile, "get") else ""
	if not hidden and frappe.get_meta("POS Profile").has_field("retail_hidden_payment_modes"):
		hidden = frappe.db.get_value("POS Profile", profile.name, "retail_hidden_payment_modes") or ""
	names = {part.strip().lower() for part in hidden.split(",") if part.strip()}
	if mode_of_payment.lower() in names:
		return True
	if is_card_mode(mode_of_payment):
		return False  # chosen in Helcim Settings, so Helcim charges it
	# These belong to other systems. The web till never takes them.
	name = mode_of_payment.strip().lower()
	return "clover" in name or "ecom" in name or name in ("credit card", "other")


@frappe.whitelist()
def search_items(query: str = "", pos_profile: str | None = None, limit: int = 20) -> list[dict]:
	"""Products by SKU, barcode, any other code, or name. A full code is an exact hit."""
	require_till()
	query = (query or "").strip()
	if not query or not pos_profile:
		return []
	profile = _profile_doc(pos_profile)
	require_current_opening(pos_profile)

	exact = find_exact(query)
	item = exact and frappe.db.get_value("Item", exact, ["disabled", "is_sales_item", "has_variants"], as_dict=True)
	if item and not item.has_variants and not item.disabled and item.is_sales_item:
		return [{**_serialize_item(exact, profile), "exact": True}]
	rows = [_serialize_item(code, profile) for code in find_items(query, cint(limit) or 20)]
	if item and not item.has_variants:
		# The code is one of a product that isn't sold, such as an old "DS". List what else matches,
		# but the register must not add one of those by itself when that code is scanned.
		for row in rows:
			row["exact"] = False
	return rows


@frappe.whitelist()
def get_item(item_code: str, pos_profile: str) -> dict:
	require_till()
	profile = _profile_doc(pos_profile)
	require_current_opening(pos_profile)
	return _serialize_item(item_code, profile)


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
	from retail_store.pos.exchange import preview_exchange

	require_till()
	data = parse_json(cart, {})
	check_profile(data.get("pos_profile"))
	require_current_opening(data.get("pos_profile"))
	exchange = preview_exchange(data)
	if data.get("items") or not exchange:
		doc = _build_invoice(data)
		payload = _invoice_payload(doc)
	else:
		payload = {"items": [], "taxes": [], "payments": [], "net_total": 0, "grand_total": 0, "remaining": 0, "item_count": 0}
	if exchange:
		exchange["applied"] = payload.get("exchange_credit") or 0
		exchange["refund"] = money(exchange["credit"] - exchange["applied"])
		payload["exchange"] = exchange
	_publish_display(data["pos_profile"], payload, data.get("sale_key"))
	return with_stock_left(payload, _profile_doc(data["pos_profile"]).warehouse)


def _opening_name(pos_profile: str | None = None) -> str | None:
	shift = _open_shift(pos_profile=pos_profile)
	return shift.name if shift else None


def _park_filters(pos_profile: str, device_id: str | None = None) -> dict:
	filters = {"docstatus": 0, "pos_profile": pos_profile, "is_pos": 1}
	filters["retail_parked"] = 1
	opening = _opening_name(pos_profile)
	if opening:
		filters["retail_opening_entry"] = opening
	if device_id:
		filters["retail_device_id"] = device_id
	return filters


@frappe.whitelist(methods=["POST"])
def park_sale(cart=None) -> dict:
	"""Save the cart as a draft. Drafts never post stock or GL."""
	require_till()
	data = parse_json(cart, {})
	if not data.get("items"):
		frappe.throw(_("Add an item before parking the sale."))
	device_id = (data.get("device_id") or "").strip()
	if not device_id:
		frappe.throw(_("This browser could not be identified, so the sale cannot be parked."))
	shift = _need_shift(data.get("pos_profile"))

	doc = _build_invoice(data, draft_name=data.get("name"))
	_hold(doc, shift, device_id)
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
	fields = ["name", "customer", "customer_name", "grand_total", "modified", "owner", "remarks"]
	fields.append("retail_park_note")
	rows = frappe.get_all(
		SALE,
		filters=_park_filters(pos_profile, device_id),
		fields=fields,
		order_by="modified desc",
		limit=50,
	)
	from retail_store.pos.helcim import recoverable_card_drafts
	by_name = {row.name: row for row in rows}
	for card_draft in recoverable_card_drafts(pos_profile, device_id):
		if card_draft.name in by_name:
			by_name[card_draft.name].update(card_draft=1, card_status=card_draft.card_status)
		else:
			rows.append(card_draft)
	for row in rows:
		items = frappe.get_all(
			"Sales Invoice Item",
			filters={"parent": row.name},
			fields=["item_name", "qty", "amount"],
			order_by="idx asc",
		)
		row["items"] = items
		row["park_note"] = row.get("retail_park_note") or row.get("remarks")
		row["item_count"] = sum(flt(i.qty) for i in items)
	return rows


@frappe.whitelist()
def retrieve_sale(name: str, device_id: str | None = None) -> dict:
	require_till()
	doc = _get_draft(name)
	from retail_store.pos.helcim import _purchases, _saved_cart, is_legacy_card_draft
	legacy = is_legacy_card_draft(doc)
	card_attempts = _purchases(name)
	if not card_attempts:
		require_current_opening(doc.pos_profile)
	if device_id and doc.retail_device_id != device_id:
		if not (card_attempts and (legacy or not doc.get("retail_device_id"))):
			frappe.throw(_("This parked sale belongs to another register browser."))
	if device_id and card_attempts and (legacy or not doc.get("retail_device_id")):
		# Explicit retrieval assigns an unassigned card draft to this browser.
		frappe.db.set_value(SALE, name, "retail_device_id", device_id, update_modified=False)
		doc.retail_device_id = device_id
	payload = _invoice_payload(doc)
	payload["park_note"] = doc.get("retail_park_note")
	payload["device_id"] = doc.get("retail_device_id")
	payload["cart"] = parse_json(doc.get("retail_cart"), None)  # as the cashier entered it
	if card_attempts:
		if not payload["cart"] or not payload["cart"].get("items"):
			payload["cart"] = _saved_cart(doc)
		opened = next((a for a in card_attempts if a.status in ("Pending", "Timed Out")), None)
		if opened:
			payload["card_attempt"] = {
				"transaction": opened.name,
				"status": opened.status,
				"amount": opened.amount,
				"timeout_seconds": timeout_seconds(),
			}
	_publish_display(doc.pos_profile, payload, (payload["cart"] or {}).get("sale_key"))
	return payload


@frappe.whitelist()
def count_parked_for_shift(pos_opening_entry: str) -> dict:
	"""Used by Open / Close to warn before a shift close deletes parked drafts."""
	require_till()
	opening = frappe.get_doc("POS Opening Entry", pos_opening_entry)
	check_profile(opening.pos_profile)
	count = frappe.db.count(SALE, _parked_in(pos_opening_entry))
	return {"count": count, "pos_opening_entry": pos_opening_entry}


def _parked_in(pos_opening_entry: str) -> dict:
	return {
		"docstatus": 0,
		"retail_web_register": 1,
		"retail_parked": 1,
		"retail_opening_entry": pos_opening_entry,
	}


def delete_parked_for_shift(pos_opening_entry: str) -> int:
	"""Delete the web register's parked drafts of a closed shift. Drafts have no stock or GL."""
	names = frappe.get_all(SALE, filters=_parked_in(pos_opening_entry), pluck="name")
	names = [name for name in names if not has_live_card_attempt(name)]  # kept for a manager to settle
	deleted = 0
	from retail_store.pos.helcim import _linked_transactions, detach_discarded_card_attempts
	for name in names:
		# Keep drafts with timed-out card attempts so the cashier can retrieve and recheck them.
		linked = _linked_transactions(name)
		if any(row.status not in ("Cancelled", "Declined") for row in linked):
			continue
		if linked:
			detach_discarded_card_attempts(name)
		frappe.delete_doc(SALE, name, ignore_permissions=True, force=1)
		deleted += 1
	return deleted


def on_closing_submit(doc, method=None) -> None:
	if doc.get("pos_opening_entry"):
		delete_parked_for_shift(doc.pos_opening_entry)


@frappe.whitelist(methods=["POST"])
def discard_sale(name: str | None = None, device_id: str | None = None) -> dict:
	"""Clear a retrieved parked draft. Nothing is posted: drafts have no stock or GL."""
	require_till()
	if name and frappe.db.exists(SALE, name):
		doc = _get_draft(name)
		from retail_store.pos.helcim import assert_discard_card_attempts, detach_discarded_card_attempts, is_legacy_card_draft
		legacy = is_legacy_card_draft(doc)
		if device_id and doc.retail_device_id and doc.retail_device_id != device_id and not legacy:
			frappe.throw(_("This parked sale belongs to another register browser."))
		assert_discard_card_attempts(name, legacy=legacy)
		detach_discarded_card_attempts(name, legacy=legacy)
		# Till roles can't delete invoices. This is only ever a draft of the web register.
		frappe.delete_doc(SALE, name, ignore_permissions=True)
	return {"ok": True}


@frappe.whitelist(methods=["POST"])
def delete_parked(name: str) -> dict:
	return discard_sale(name)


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
def take_payment(cart=None, tender=None) -> dict:
	"""Add one tender and keep the sale as a draft until it is paid."""
	require_till()
	data = parse_json(cart, {})
	tender = parse_json(tender, {})
	mode = tender.get("mode_of_payment")
	amount = money(tender.get("amount"))
	if not mode or amount <= 0:
		frappe.throw(_("Choose a payment method and an amount."))
	if is_card_mode(mode):
		frappe.throw(_("Charge the card with Helcim Card, not as a tender."))
	shift = _need_shift(data.get("pos_profile"))
	_refuse_hidden_modes([{"mode_of_payment": mode, "amount": amount}], _profile_doc(data["pos_profile"]))
	payments = list(data.get("payments") or [])
	check_payments([*payments, {"mode_of_payment": mode, "amount": amount}], invoice=data.get("name"))

	if not is_drawer_cash(mode):
		priced = _build_invoice({**data, "payments": []})
		amount = cap_non_cash(amount, remaining(flt(priced.grand_total) - clearing_of(priced), payments))
		if not amount:
			frappe.throw(_("This sale is already paid."))

	row = {"mode_of_payment": mode, "amount": amount}
	if tender.get("gift_card"):
		row["gift_card"] = tender.get("gift_card")
	payments.append(row)
	doc = _build_invoice({**data, "payments": payments}, draft_name=data.get("name"))
	require_item_prices(doc)
	_hold(doc, shift, (data.get("device_id") or "").strip())
	doc.save()
	payload = _invoice_payload(doc)
	payload["settled"] = payload["remaining"] == 0
	_publish_display(data["pos_profile"], payload, data.get("sale_key"))
	return payload


@frappe.whitelist(methods=["POST"])
def submit_sale(cart=None, on_account: int | str = 0) -> dict:
	"""Submit a fully paid sale, or one on the customer's account."""
	require_till()
	data = parse_json(cart, {})
	shift = _need_shift(data.get("pos_profile"))

	if cint(on_account):
		if data.get("exchange"):
			frappe.throw(_("An exchange can't go on account. Take a payment, or do the return on its own."))
		return _submit_on_account(data, shift)
	if data.get("exchange"):
		from retail_store.pos.exchange import submit_exchange

		result = submit_exchange(data, shift)
	else:
		result = _finish_sale(_build_invoice(data, draft_name=data.get("name")), shift)
	_publish_display(data["pos_profile"], {"items": [], "grand_total": 0, "item_count": 0})
	return result


def check_paid(doc) -> None:
	require_item_prices(doc)
	unpaid = _invoice_payload(doc)["remaining"]
	if unpaid > 0.009:
		frappe.throw(_("The sale still has {0} unpaid.").format(unpaid))


def _finish_sale(doc, shift) -> dict:
	check_paid(doc)
	assert_no_open_card_attempts(doc.name, doc.payments)
	doc.retail_parked = 0
	doc.retail_cart = None
	doc.retail_opening_entry = shift.name
	doc.save()
	doc.submit()
	result = _invoice_payload(doc)
	result["submitted"] = True
	return result


def _submit_on_account(data: dict, shift) -> dict:
	"""Unpaid or partly paid sale against a named customer.

	It is priced and checked like any sale of the register, then saved as a normal Sales
	Invoice (is_pos = 0). Cash already taken becomes a Payment Entry and the rest stays
	outstanding on the customer.
	"""
	profile = _profile_doc(data["pos_profile"])
	customer = data.get("customer")
	if not customer or customer == _default_customer(profile) or is_walk_in_customer(customer):
		frappe.throw(_("Add a customer before putting a sale on account."))
	if any(row.get("gift_card") for row in data.get("items") or []):
		frappe.throw(_("A gift card has to be paid in full at the register. It can't go on account or on layaway."))
	payments = [pay for pay in data.get("payments") or [] if flt(pay.get("amount"))]
	check_payments(payments, cash_only=True)

	if data.get("name"):
		assert_no_live_card_attempt(data["name"])
	invoice = _build_invoice({**data, "payments": []})  # checks the discount limit too
	require_item_prices(invoice)
	paid = money(sum(flt(pay["amount"]) for pay in payments))
	if paid >= money(invoice.grand_total):
		frappe.throw(_("This sale is already paid. Finish it as a normal sale."))
	invoice.is_pos = 0
	invoice.is_created_using_pos = 0
	invoice.payments = []
	invoice.retail_opening_entry = shift.name
	invoice.insert()
	invoice.submit()
	for pay in payments:
		receive_cash(
			customer, invoice.company, pay["amount"], pay["mode_of_payment"], shift.name, invoice=invoice.name
		)

	if data.get("name") and frappe.db.exists(SALE, data["name"]):
		_get_draft(data["name"])
		frappe.delete_doc(SALE, data["name"], ignore_permissions=True)

	invoice.reload()
	return {
		"name": invoice.name,
		"doctype": SALE,
		"grand_total": invoice.grand_total,
		"outstanding_amount": invoice.outstanding_amount,
		"submitted": True,
		"on_account": True,
	}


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
		if filters.get("from_time") and _clock(row.posting_time) < str(filters["from_time"]):
			return False
		if filters.get("to_time") and _clock(row.posting_time)[: len(str(filters["to_time"]))] > str(filters["to_time"]):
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
	si_fields = pos_fields + ["is_pos", "update_stock", "retail_exchange_ref", "redeem_loyalty_points"]
	rows = []
	for row in frappe.get_all("POS Invoice", filters={"docstatus": 1}, fields=pos_fields, order_by="creation desc", limit=2000):
		row["doctype"] = "POS Invoice"
		if match(row):
			rows.append(row)
	for row in frappe.get_all(
		"Sales Invoice",
		filters={"docstatus": 1, "is_consolidated": 0},
		fields=si_fields,
		order_by="creation desc",
		limit=2000,
	):
		row["doctype"] = "Sales Invoice"
		if match(row):
			rows.append(row)

	if filters.get("payment_method") and rows:
		paid = {
			(p.parenttype, p.parent)
			for p in frappe.get_all(
				"Sales Invoice Payment",
				filters={
					"parent": ["in", [row.name for row in rows]],
					"parenttype": ["in", ["POS Invoice", "Sales Invoice"]],
					"mode_of_payment": filters["payment_method"],
				},
				fields=["parent", "parenttype"],
			)
		}
		rows = [row for row in rows if (row.doctype, row.name) in paid]

	rows.sort(key=lambda r: (str(r.get("posting_date") or ""), _clock(r.get("posting_time")), r.name), reverse=True)
	total = len(rows)
	page = rows[start : start + limit]
	customer_names = {row.customer for row in page if row.customer}
	customers = {
		c.name: c
		for c in frappe.get_all(
			"Customer", filters={"name": ["in", list(customer_names)]}, fields=["name", "email_id", "mobile_no"]
		)
	} if customer_names else {}
	warehouses = {row.set_warehouse for row in page if row.get("set_warehouse")}
	outlets = {
		o.warehouse: o.name
		for o in frappe.get_all(
			"Store Outlets", filters={"warehouse": ["in", list(warehouses)]}, fields=["name", "warehouse"]
		)
	} if warehouses else {}
	for row in page:
		row["status_label"] = _history_status(row)
		customer = customers.get(row.customer)
		row["email"] = customer.email_id if customer else None
		row["phone"] = customer.mobile_no if customer else None
		row["outlet"] = outlets.get(row.get("set_warehouse")) if row.get("set_warehouse") else None
		row["items"] = frappe.get_all(
			"POS Invoice Item" if row.doctype == "POS Invoice" else "Sales Invoice Item",
			filters={"parent": row.name},
			fields=[
				"name", "item_code", "item_name", "qty", "rate", "amount",
				"price_list_rate", "discount_percentage", "discount_amount",
				*(["retail_line_note", GIFT_CARD_FIELD] if row.doctype == SALE else []),
			],
			order_by="idx asc",
		)
		row["payments"] = frappe.get_all(
			"Sales Invoice Payment",
			filters={"parent": row.name, "parenttype": row.doctype},
			fields=["mode_of_payment", "amount"],
		)
		row["exchange_ref"] = row.get("retail_exchange_ref")
		row["posting_time"] = _clock(row.get("posting_time"))
	_mark_returnable(page)
	return {
		"rows": page,
		"total": total,
		"start": start,
		"limit": limit,
		"registers": sorted({r.pos_profile for r in rows if r.get("pos_profile")}),
		"sold_by": sorted({r.owner for r in rows}),
		"warehouses": sorted({r.set_warehouse for r in rows if r.get("set_warehouse")}),
		"payment_methods": frappe.get_all("Mode of Payment", filters={"enabled": 1}, pluck="name", order_by="name"),
		"date_format": frappe.db.get_single_value("System Settings", "date_format") or "yyyy-mm-dd",
	}


def _clock(value) -> str:
	"""09:05:00, from a time or a timedelta."""
	return str(value or "").split(".")[0].zfill(8) if value is not None else ""


def _mark_returnable(rows) -> None:
	"""Say for each sale whether something can still be returned, and how."""
	for doctype in (SALE, "POS Invoice"):
		sales = {r.name: r for r in rows if r.doctype == doctype and not cint(r.is_return) and flt(r.grand_total) >= 0}
		for name, left in quantities_left(doctype, {name: row["items"] for name, row in sales.items()}).items():
			row = sales[name]
			row["can_return"] = any(qty > 0 for qty in left.values())
			# Other sales become a credit note that a manager finishes in the Desk.
			row["till_return"] = doctype == SALE and cint(row.is_pos) and not cint(row.redeem_loyalty_points)
			sold = sum(abs(flt(item.qty)) for item in row["items"])
			if row["can_return"] and sum(left.values()) < sold:
				row["status_label"] = "Partly returned"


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
	"""A draft credit note for a sale the register can't return itself, for a manager to finish in the Desk."""
	require_till()
	check_profile(pos_profile)
	if doctype not in ("POS Invoice", "Sales Invoice"):
		frappe.throw(_("Choose a POS Invoice or Sales Invoice."))
	try:
		if doctype == "POS Invoice":
			from erpnext.accounts.doctype.pos_invoice.pos_invoice import make_sales_return
		else:
			from erpnext.accounts.doctype.sales_invoice.sales_invoice import make_sales_return
	except ImportError:
		from erpnext.accounts.doctype.sales_invoice.sales_invoice import make_sales_return
	original = frappe.get_doc(doctype, name)
	check_returnable(original)
	# A sale of either till is refunded as a till sale, with its payments. Others are credited.
	if original.pos_profile:
		check_profile(original.pos_profile)
	ret = make_sales_return(name)
	if cint(ret.is_pos):
		ret.pos_profile = pos_profile
	ret.insert()
	return {"doctype": ret.doctype, "name": ret.name, "grand_total": ret.grand_total}


def shown_sale(pos_profile: str) -> dict:
	return frappe.cache().get_value(f"{DISPLAY_KEY}:{pos_profile}") or {
		"items": [],
		"grand_total": 0,
		"item_count": 0,
	}


@frappe.whitelist()
def get_customer_display(pos_profile: str) -> dict:
	from retail_store.pos.customer_join import first_name_of, waiting

	require_till()
	check_profile(pos_profile)
	shown = shown_sale(pos_profile)
	joining = waiting(pos_profile, shown.get("sale_key"))
	if joining:
		# The register takes a moment to pick up a customer who added themselves.
		shown = {**shown, "has_customer": True, "customer_first_name": first_name_of(joining), "can_join": False}
	return shown


@frappe.whitelist()
def apply_coupon(cart=None, coupon_code: str | None = None) -> dict:
	require_till()
	data = parse_json(cart, {})
	if data.get("pos_profile"):
		check_profile(data.get("pos_profile"))
	require_current_opening(data.get("pos_profile"))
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
	if not flt(payload.get("discount_amount")) and not any(
		flt(row.get("discount_percentage")) or flt(row.get("discount_amount")) or row.get("is_free_item")
		for row in payload["items"]
	):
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
def get_cash_due(grand_total, pos_profile: str) -> dict:
	require_till()
	profile = _profile_doc(pos_profile)
	currency = profile.currency or frappe.get_cached_value("Company", profile.company, "default_currency")
	return rounding_preview(grand_total, profile.company, currency)


@frappe.whitelist(methods=["POST"])
def email_receipt(invoice: str, email: str | None = None) -> dict:
	"""Email the receipt of a finished sale, to the typed address or the customer's own."""
	require_till()
	doc = frappe.get_doc(SALE, invoice)
	doc.check_permission("read")
	if doc.pos_profile:
		check_profile(doc.pos_profile)
	if cint(doc.docstatus) != 1:
		frappe.throw(_("The sale must be submitted before its receipt can be emailed."))
	recipient = (email or "").strip() or frappe.db.get_value("Customer", doc.customer, "email_id")
	if not recipient:
		frappe.throw(_("Add an email address to send the receipt."))
	frappe.utils.validate_email_address(recipient, throw=True)
	frappe.sendmail(
		recipients=[recipient],
		subject=_("Your receipt {0}").format(doc.name),
		message=frappe.render_template("retail_store/templates/print/pos_receipt.html", {"doc": doc}),
		reference_doctype=SALE,
		reference_name=doc.name,
	)
	return {"sent": True, "email": recipient, "invoice": doc.name}
