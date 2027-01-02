"""Expected vs counted amounts for the web register Open / Close page.

The desk POS still uses a blind close. The web register shows expected
figures, as the owner asked: cash expected = opening float + cash sales
- cash refunds +/- till cash in/out.
"""

from __future__ import annotations

import frappe
from frappe.utils import flt

from retail_store.pos.access import check_profile, require_till
from retail_store.pos.cash import _company_currency, _is_drawer_cash, _load_open_entry, _profile_modes
from retail_store.pos.denominations import denominations_for_client
from retail_store.pos.till_cash import get_deposits, get_submitted_movements, signed_amount
from retail_store.pos.exchange import EXCHANGE_MODE
from retail_store.pos.helcim_close_check import check_close
from retail_store.pos.web_denominations import total_from_counts, web_denominations


@frappe.whitelist()
def get_open_close_context(pos_profile: str | None = None) -> dict:
	require_till()
	from retail_store.pos.register import _open_shift

	if pos_profile:
		check_profile(pos_profile)
	shift = _open_shift(pos_profile=pos_profile)
	if not shift:
		from retail_store.pos.cash import get_register_context, list_pos_profiles

		profiles = list_pos_profiles()
		pos_profile = pos_profile or (profiles[0] if profiles else None)
		context = get_register_context(pos_profile) if pos_profile else {}
		context.update(
			{
				"mode": "open",
				"profiles": profiles,
				"denominations": web_denominations(),
				"desk_denominations": denominations_for_client(),
			}
		)
		return context

	opening = _load_open_entry(shift.name)
	preview = expected_rows(opening)
	outlet = None
	warehouse = frappe.db.get_value("POS Profile", opening.pos_profile, "warehouse")
	if warehouse:
		outlet = frappe.db.get_value("Store Outlets", {"warehouse": warehouse}, "name")
	from retail_store.pos.register import count_parked_for_shift

	context = {
		"mode": "close",
		"pos_opening_entry": opening.name,
		"pos_profile": opening.pos_profile,
		"company": opening.company,
		"outlet": outlet or opening.company,
		"register": opening.pos_profile,
		"opening_time": str(opening.period_start_date),
		"closure_number": _next_closure_number(opening.company),
		"currency": _company_currency(opening.company),
		"denominations": web_denominations(),
		"modes": preview,
		"expected_total": flt(sum(flt(row["expected_amount"]) for row in preview), 2),
		**exchange_clearing_summary(opening),
		"discounts_by_cashier": discounts_by_cashier(opening),
		"open_price_sales": open_price_sales_by_cashier(opening),
		"helcim_reconciliation": check_close(opening),
		"expected_help": "Expected is the amount the system processed this session for each payment method: payments on submitted sales, minus change and refunds. Cash also includes the opening float, cash in/out, and cash taken for layaways and sales on account. Compare it with the till and the terminal totals.",
		"parked_count": count_parked_for_shift(opening.name)["count"],
		**shift_return_totals(opening),
		"cash_movements": get_submitted_movements(opening.name),
	}
	from retail_store.pos.blind_cash import filter_preview, is_blind

	return filter_preview(context) if is_blind() else context


def _closing(opening):
	"""What ERPNext's own POS Closing Entry will hold for this shift. Read once per request."""
	from erpnext.accounts.doctype.pos_closing_entry.pos_closing_entry import make_closing_entry_from_opening

	if not opening.flags.get("retail_closing"):
		opening.flags.retail_closing = make_closing_entry_from_opening(opening)
	return opening.flags.retail_closing


def session_invoices(opening) -> list[str]:
	"""The sales and returns that the closing of this shift counts."""
	return [row.sales_invoice for row in _closing(opening).sales_invoices]


def change_payment_row(rows: list, change_account: str | None):
	"""Select the payment row as ERPNext POS Closing Entry does."""
	def is_cash(row) -> bool:
		payment_type = row.get("type")
		if not payment_type and row.get("mode_of_payment"):
			payment_type = frappe.db.get_value("Mode of Payment", row.get("mode_of_payment"), "type")
		return payment_type == "Cash"

	account_rows = [row for row in rows if row.get("account") == change_account]
	return (
		next((row for row in account_rows if is_cash(row)), None)
		or next(iter(account_rows), None)
		or next((row for row in rows if is_cash(row)), None)
	)


def payments_net_of_change(doctype: str, invoices: list[str], fields: list[str]) -> list:
	"""Return payment copies with each invoice's change deducted once."""
	if not invoices:
		return []
	query_fields = list(dict.fromkeys(fields + ["parent", "mode_of_payment", "amount", "account", "type"]))
	rows = [
		frappe._dict(row)
		for row in frappe.get_all(
			"Sales Invoice Payment",
			filters={"parent": ["in", invoices], "parenttype": doctype},
			fields=query_fields,
			order_by="idx asc",
			limit_page_length=0,
		)
	]
	by_invoice = {}
	for row in rows:
		by_invoice.setdefault(row.get("parent"), []).append(row)

	# Payment amounts are in the invoice currency, so use change_amount, as
	# ERPNext's POS Closing Entry does. base_change_amount is in company currency.
	for invoice in frappe.get_all(
		doctype,
		filters={"name": ["in", invoices]},
		fields=["name", "change_amount", "account_for_change_amount"],
		limit_page_length=0,
	):
		change = flt(invoice.get("change_amount"))
		if not change:
			continue
		row = change_payment_row(
			by_invoice.get(invoice.get("name"), []),
			invoice.get("account_for_change_amount"),
		)
		if row is not None:
			row.amount = flt(row.amount) - change
	return rows


def processed_by_mode(opening) -> dict[str, float]:
	"""Payments of this session less change and refunds, as POS Closing Entry works them out."""
	return {row.mode_of_payment: flt(row.expected_amount, 2) for row in _closing(opening).payment_reconciliation}


def exchange_clearing_summary(opening) -> dict:
	"""Returns and the sales they pay for cancel out here. Anything left needs a look."""
	net = processed_by_mode(opening).get(EXCHANGE_MODE, 0)
	warning = ""
	if net:
		currency = _company_currency(opening.company) or "CAD"
		warning = f"Exchange Clearing does not net to 0 for this session ({currency} {net:.2f}). Check the exchange records."
	return {"exchange_clearing_net": net, "exchange_clearing_warning": warning}


def open_price_sales_by_cashier(opening) -> list[dict]:
	"""Submitted open-price lines in this session, grouped by invoice owner."""
	from retail_store.pos.gift_card_sales import get_gift_card_item
	from retail_store.pos.register import _item_price

	gift_card = get_gift_card_item()
	names = session_invoices(opening)
	if not names:
		return []
	doctype = "Sales Invoice"
	invoices = frappe.get_all(
		doctype,
		filters={"name": ["in", names], "docstatus": 1, "is_return": 0},
		fields=["name", "owner", "posting_date", "posting_time", "creation"],
		order_by="posting_date asc, posting_time asc, creation asc",
		limit_page_length=0,
	)
	if not invoices:
		return []
	price_list = frappe.db.get_value("POS Profile", opening.pos_profile, "selling_price_list")
	lines = frappe.get_all(
		doctype + " Item",
		filters={"parent": ["in", [inv.name for inv in invoices]], "parenttype": doctype},
		fields=["parent", "idx", "item_code", "item_name", "qty", "rate", "price_list_rate", "amount"],
		order_by="parent asc, idx asc",
		limit_page_length=0,
	)
	by_invoice = {}
	open_items = {}
	for line in lines:
		code = line.get("item_code")
		if not code or code == gift_card or flt(line.get("qty")) < 0:
			continue
		if code not in open_items:
			open_items[code] = _item_price(code, price_list) <= 0
		if open_items[code]:
			by_invoice.setdefault(line.parent, []).append(line)

	groups = {}
	for inv in invoices:
		for line in by_invoice.get(inv.name, []):
			user = inv.owner
			if user not in groups:
				groups[user] = {
					"cashier": user,
					"cashier_name": frappe.utils.get_fullname(user) or user,
					"count": 0,
					"total": 0.0,
					"lines": [],
				}
			typed = flt(line.get("price_list_rate")) or flt(line.get("rate"))
			amount = flt(line.get("amount"), 2)
			group = groups[user]
			group["lines"].append({
				"invoice": inv.name,
				"posting_date": str(inv.get("posting_date")) if inv.get("posting_date") else None,
				"posting_time": str(inv.get("posting_time")) if inv.get("posting_time") is not None else "",
				"item_code": line.get("item_code"),
				"item_name": line.get("item_name") or line.get("item_code"),
				"qty": flt(line.get("qty")),
				"price": typed,
				"amount": amount,
			})
			group["count"] += 1
			group["total"] = flt(group["total"] + amount, 2)
	return list(groups.values())


def discounts_by_cashier(opening, names=None) -> list[dict]:
	"""Invoice and item discounts on submitted sales, grouped by invoice owner."""
	names = session_invoices(opening) if names is None else names
	if not names:
		return []
	doctype = "Sales Invoice"
	fields = ["name", "owner", "discount_amount"]
	get_meta = getattr(frappe, "get_meta", None)
	if get_meta:
		meta = get_meta(doctype)
		for field in ("retail_discount_log", "retail_discount_applied_by", "coupon_code", "retail_pricing_rule"):
			if meta.has_field(field) is True:
				fields.append(field)
	invoices = frappe.get_all(
		doctype,
		filters={"name": ["in", names], "docstatus": 1, "is_return": 0},
		fields=fields,
		limit_page_length=0,
	)
	if not invoices:
		return []
	line_totals = {}
	# ERPNext item discount_amount is per unit. Do not add distributed discounts:
	# those are the invoice-level discount already included in invoice.discount_amount.
	for item in frappe.get_all(
		doctype + " Item",
		filters={"parent": ["in", [row.name for row in invoices]], "parenttype": doctype},
		fields=["parent", "qty", "discount_amount", "discount_percentage", "price_list_rate"],
		limit_page_length=0,
	):
		per_unit = flt(item.get("discount_amount"))
		if not per_unit and flt(item.get("discount_percentage")):
			per_unit = flt(item.get("price_list_rate")) * flt(item.get("discount_percentage")) / 100.0
		line_totals[item.parent] = line_totals.get(item.parent, 0.0) + flt(per_unit * flt(item.qty), 2)

	by_user = {}
	from retail_store.pos.register_discounts import parse_log

	def bucket_for(user):
		return by_user.setdefault(user, {
			"cashier": user,
			"cashier_name": frappe.utils.get_fullname(user) or user,
			"discounted_sales": 0,
			"invoice_discounts": 0.0,
			"item_discounts": 0.0,
			"discount_total": 0.0,
			"manual_total": 0.0,
			"promo_total": 0.0,
		})

	for inv in invoices:
		invoice_discount = flt(inv.discount_amount, 2)
		item_discount = flt(line_totals.get(inv.name, 0), 2)
		log = parse_log(inv.get("retail_discount_log"))
		line_log = [entry for entry in log if entry.get("source") == "manual_line"]
		shares = {}

		def share(user):
			return shares.setdefault(user, [0.0, 0.0])

		if line_log:
			others = [entry for entry in log if entry.get("source") != "manual_line" and entry.get("user")]
			invoice_user = others[-1]["user"] if others else (inv.get("retail_discount_applied_by") or inv.owner)
			if invoice_discount:
				share(invoice_user)[0] += invoice_discount
			remaining_items = item_discount
			for entry in line_log:
				amount = min(remaining_items, flt(entry.get("discount_amount"), 2))
				if amount > 0:
					share(entry.get("user") or inv.owner)[1] += amount
					remaining_items = flt(remaining_items - amount, 2)
			if remaining_items:
				share(inv.owner)[1] += remaining_items
		else:
			share(inv.owner)[:] = [invoice_discount, item_discount]

		for user, (user_invoice, user_items) in shares.items():
			bucket = bucket_for(user)
			user_invoice = flt(user_invoice, 2)
			user_items = flt(user_items, 2)
			total = flt(user_invoice + user_items, 2)
			if total:
				bucket["discounted_sales"] += 1
				bucket["invoice_discounts"] = flt(bucket["invoice_discounts"] + user_invoice, 2)
				bucket["item_discounts"] = flt(bucket["item_discounts"] + user_items, 2)
				bucket["discount_total"] = flt(bucket["discount_total"] + total, 2)
				manual_lines = flt(sum(flt(e.get("discount_amount")) for e in line_log), 2)
				invoice_is_manual = any(e.get("source") == "manual" for e in log) or not (
					inv.get("coupon_code") or inv.get("retail_pricing_rule")
				)
				manual = flt(manual_lines + (user_invoice if invoice_is_manual else 0), 2)
				if manual > total:
					manual = total
				bucket["manual_total"] = flt(bucket["manual_total"] + manual, 2)
				bucket["promo_total"] = flt(bucket["promo_total"] + total - manual, 2)
	return [by_user[user] for user in sorted(by_user, key=lambda u: by_user[u]["cashier_name"] or "")]


def expected_rows(opening, breakdown: dict | None = None) -> list[dict]:
	processed = processed_by_mode(opening)
	opening_float = {d.mode_of_payment: flt(d.opening_amount) for d in opening.balance_details}

	# Cash in/out during the session.
	movements = get_submitted_movements(opening.name)
	deposits = get_deposits(opening.name)
	net = flt(sum(signed_amount(m) for m in movements) + deposits, 2)
	cash_mode = next(
		(m["mode_of_payment"] for m in _profile_modes(opening.pos_profile) if m["is_cash"]),
		None,
	)

	names = []
	for mode in _profile_modes(opening.pos_profile):
		if mode["mode_of_payment"] not in names:
			names.append(mode["mode_of_payment"])
	for name in list(processed) + list(opening_float):
		if name not in names:
			names.append(name)

	class Row:
		def __init__(self, opening_amount, expected_amount):
			self.opening_amount = opening_amount
			self.expected_amount = expected_amount

	rows = {}
	for name in names:
		mode_type = frappe.db.get_value("Mode of Payment", name, "type")
		expected = flt(processed.get(name, 0), 2)
		opened = flt(opening_float.get(name, 0), 2)
		if _is_drawer_cash(name, mode_type) or name == cash_mode:
			expected = flt(expected + opened + (net if name == cash_mode else 0), 2)
		rows[name] = Row(opened, expected)

	from retail_store.pos.register import _mode_hidden

	profile = frappe.get_cached_doc("POS Profile", opening.pos_profile)
	merged = {}
	for name, row in rows.items():
		if name == EXCHANGE_MODE:
			continue
		# One row per payment type. Duplicate Loyalty rows are merged.
		key = name
		mode_type = frappe.db.get_value("Mode of Payment", name, "type")
		expected = flt(row.expected_amount, 2)
		hidden = _mode_hidden(profile, name)
		if hidden and not expected:
			continue
		system_tracked = _system_tracked(name, mode_type)
		entry = merged.get(key) or {
			"mode_of_payment": name,
			"is_cash": _is_drawer_cash(name, mode_type),
			"opening_amount": 0,
			"expected_amount": 0,
			"system_tracked": system_tracked,
			"hidden_on_till": hidden,
		}
		entry["opening_amount"] = flt(entry["opening_amount"] + flt(row.opening_amount), 2)
		entry["expected_amount"] = flt(entry["expected_amount"] + expected, 2)
		if system_tracked:
			entry["counted_amount"] = entry["expected_amount"]
			entry["difference"] = None
		else:
			entry["counted_amount"] = entry["expected_amount"] if not entry["is_cash"] else 0
			entry["difference"] = flt((entry["counted_amount"] or 0) - entry["expected_amount"], 2)
		merged[key] = entry
	if breakdown is not None:
		cash = [row for row in merged.values() if row["is_cash"]]
		cash_names = [row["mode_of_payment"] for row in cash]
		included = cash_mode in cash_names
		breakdown.update(
			{
				"opening_float": flt(sum(flt(row["opening_amount"]) for row in cash), 2),
				"cash_sales": flt(sum(flt(processed.get(name, 0), 2) for name in cash_names), 2),
				"pay_ins": flt(sum(flt(m["amount"], 2) for m in movements if m["direction"] == "In"), 2) if included else 0,
				"pay_outs": flt(sum(flt(m["amount"], 2) for m in movements if m["direction"] != "In"), 2) if included else 0,
				"deposits": flt(deposits, 2) if included else 0,
				"expected_cash": flt(sum(flt(row["expected_amount"]) for row in cash), 2),
			}
		)
		# Keep the displayed breakdown equal to the rounded Close total in edge cases,
		# for example when Close leaves out a hidden cash payment method.
		total = (
			breakdown["opening_float"] + breakdown["cash_sales"] + breakdown["pay_ins"]
			- breakdown["pay_outs"] + breakdown["deposits"]
		)
		other = flt(breakdown["expected_cash"] - total, 2)
		breakdown["other"] = other
	return list(merged.values())


def _system_tracked(mode_of_payment: str, mode_type: str | None) -> bool:
	name = (mode_of_payment or "").lower()
	if "rounding" in name:
		return True
	if name in {"gift card", "loyalty", "store credit", "on account"}:
		return True
	if "loyalty" in name or "store credit" in name or "on account" in name:
		return True
	if name == "gift card":
		return True
	return False


def _next_closure_number(company: str) -> int:
	return frappe.db.count("POS Closing Entry", {"company": company, "docstatus": 1}) + 1


def shift_return_totals(opening) -> dict:
	"""Returns and exchanges of this shift. Their cash is already in the expected cash."""
	names = session_invoices(opening)
	rows = (
		frappe.get_all(
			"Sales Invoice",
			filters={"name": ["in", names], "is_return": 1},
			fields=["grand_total", "retail_exchange_ref"],
			limit_page_length=0,
		)
		if names
		else []
	)
	exchanges = [abs(flt(row.grand_total)) for row in rows if row.retail_exchange_ref]
	returns = [abs(flt(row.grand_total)) for row in rows if not row.retail_exchange_ref]
	return {
		"returns_total": flt(sum(returns), 2),
		"returns_count": len(returns),
		"exchanges_total": flt(sum(exchanges), 2),
		"exchanges_count": len(exchanges),
	}
