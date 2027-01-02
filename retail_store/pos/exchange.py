"""Returns and exchanges on the web register.

A return is ERPNext's own credit note (is_return, return_against). An exchange is that return
plus a normal sale of the new items. What the customer gets back for the returned items pays for
the new ones through the mode of payment Exchange Clearing: minus on the return, plus on the
sale, so its account stays at zero. Only the difference is paid or refunded.

The cart carries `exchange`: {original, return_items: [{row, qty}], refund_mode}, where row is the
line of the original sale. The page never sends prices or the credit: they are worked out here.
"""

from __future__ import annotations

import frappe
from frappe import _
from frappe.utils import cint, flt

from retail_store.pos.access import check_profile, require_till
from retail_store.pos.payments import money
from retail_store.pos.pictures import get_images_of

SALE = "Sales Invoice"
EXCHANGE_MODE = "Exchange Clearing"


# Setup


def exchange_account_for(company: str) -> str | None:
	return frappe.db.get_value(
		"Account", {"company": company, "account_name": EXCHANGE_MODE, "is_group": 0}, "name"
	)


def _bank_parent(company: str) -> str:
	parent = frappe.db.get_value(
		"Account", {"company": company, "is_group": 1, "account_type": "Bank"}, "name"
	) or frappe.db.get_value(
		"Account", {"company": company, "is_group": 1, "root_type": "Asset", "account_name": ["like", "%Bank%"]}, "name"
	)
	if not parent:
		frappe.throw(
			_("No bank account group was found for {0}, so Exchange Clearing cannot be created.").format(company)
		)
	return parent


def ensure_exchange_clearing(company: str) -> None:
	"""The account and the modes of payment that returns and exchanges need."""
	account = exchange_account_for(company)
	if not account:
		account = (
			frappe.get_doc(
				{
					"doctype": "Account",
					"account_name": EXCHANGE_MODE,
					"parent_account": _bank_parent(company),
					"company": company,
					"account_type": "Bank",
					"root_type": "Asset",
					"is_group": 0,
				}
			)
			.insert(ignore_permissions=True)
			.name
		)
	_ensure_mode(EXCHANGE_MODE, company, account)


def _ensure_mode(name: str, company: str, account: str) -> None:
	if frappe.db.exists("Mode of Payment", name):
		mode = frappe.get_doc("Mode of Payment", name)
	else:
		mode = frappe.get_doc({"doctype": "Mode of Payment", "mode_of_payment": name, "type": "General", "enabled": 1})
	if any(row.company == company and row.default_account for row in mode.accounts):
		return
	mode.set("accounts", [row for row in mode.accounts if row.company != company])
	mode.append("accounts", {"company": company, "default_account": account})
	mode.save(ignore_permissions=True)


# What can be returned


def block_reason(*, is_return=0, grand_total=0, fully_returned=False) -> str | None:
	"""Why a return must be refused, or None when the invoice can be returned."""
	if cint(is_return):
		return "This invoice is itself a return and cannot be returned."
	if flt(grand_total) < 0:
		return "A sale with a negative total cannot be returned."
	if fully_returned:
		return "This sale has already been fully returned."
	return None


def quantities_left(doctype: str, items: dict[str, list]) -> dict[str, dict[str, float]]:
	"""For each sale, how many of each line can still be returned: {sale: {line name: qty}}."""
	link = "sales_invoice_item" if doctype == SALE else "pos_invoice_item"
	left = {sale: {row.name: abs(flt(row.qty)) for row in rows} for sale, rows in items.items()}
	if not left:
		return {}
	returns = {
		row.name: row.return_against
		for row in frappe.get_all(
			doctype,
			filters={"return_against": ["in", list(left)], "docstatus": 1, "is_return": 1},
			fields=["name", "return_against"],
			limit_page_length=0,
		)
	}
	if not returns:
		return left
	for row in frappe.get_all(
		doctype + " Item",
		filters={"parent": ["in", list(returns)], "parenttype": doctype},
		fields=["parent", "item_code", "qty", link],
		limit_page_length=0,
	):
		sale = returns[row.parent]
		qty = abs(flt(row.qty))
		names = [row.get(link)] if row.get(link) in left[sale] else [
			line.name for line in items[sale] if line.item_code == row.item_code
		]
		for name in names:
			taken = min(left[sale][name], qty)
			left[sale][name] = flt(left[sale][name] - taken, 6)
			qty -= taken
	return left


def check_returnable(doc) -> dict[str, float]:
	"""Throws when nothing of this sale can be returned. Gives what is left of each line."""
	left = quantities_left(doc.doctype, {doc.name: doc.items})[doc.name]
	reason = block_reason(
		is_return=doc.get("is_return"),
		grand_total=doc.get("grand_total"),
		fully_returned=not any(qty > 0 for qty in left.values()),
	)
	if reason:
		frappe.throw(_(reason))
	return left


def is_till_sale(doc) -> bool:
	"""Paid at a till. Sales on account and online sales are credited by a manager in the Desk."""
	return bool(
		doc.doctype == SALE
		and cint(doc.docstatus) == 1
		and cint(doc.get("is_pos"))
		and not cint(doc.get("is_consolidated"))
		and not cint(doc.get("redeem_loyalty_points"))
	)


def _load_original(name: str, for_update=False):
	doc = frappe.get_doc(SALE, name, for_update=for_update)
	if doc.pos_profile:
		check_profile(doc.pos_profile)
	else:
		doc.check_permission("read")
	if not is_till_sale(doc):
		frappe.throw(_("Sale {0} wasn't paid at the till, so it can't be returned on this page.").format(name))
	return doc


@frappe.whitelist()
def get_return_source(name: str, pos_profile: str) -> dict:
	require_till()
	check_profile(pos_profile)
	doc = _load_original(name)
	left = check_returnable(doc)
	images = get_images_of(row.item_code for row in doc.items)
	return {
		"name": doc.name,
		"customer": doc.customer,
		"customer_name": doc.customer_name,
		"grand_total": doc.grand_total,
		"items": [
			{
				"row": row.name,
				"item_code": row.item_code,
				"item_name": row.item_name,
				"image": images.get(row.item_code),
				"gift_card": row.get("retail_gift_card"),
				"qty": flt(row.qty),
				"returnable_qty": left[row.name],
				"rate": row.rate,
			}
			for row in doc.items
			if flt(row.qty) > 0
		],
		"payments": [
			{"mode_of_payment": row.mode_of_payment, "amount": row.amount} for row in doc.payments if flt(row.amount)
		],
		"refund_modes": refund_modes(doc, pos_profile),
	}


# The return


def build_return(exchange: dict, pos_profile: str, for_update=False):
	"""The credit note for the chosen lines, not saved and with no payments yet."""
	from erpnext.accounts.doctype.sales_invoice.sales_invoice import make_sales_return

	original = _load_original(exchange.get("original"), for_update=for_update)
	left = check_returnable(original)
	wanted = {}
	for row in exchange.get("return_items") or []:
		qty = flt(row.get("qty"))
		if qty > 0:
			wanted[row.get("row")] = wanted.get(row.get("row"), 0) + qty
	if not wanted:
		frappe.throw(_("Choose at least one item to return."))
	names = {row.name: row.item_name for row in original.items}
	for row, qty in wanted.items():
		if row not in left:
			frappe.throw(_("Choose the items to return from sale {0}.").format(original.name))
		if qty - left[row] > 1e-6:
			frappe.throw(
				_("Only {0} of {1} can still be returned.").format(f"{left[row]:g}", frappe.bold(names[row]))
			)

	doc = make_sales_return(original.name)
	doc.items = [row for row in doc.items if row.sales_invoice_item in wanted]
	warehouse = frappe.get_cached_value("POS Profile", pos_profile, "warehouse")
	for idx, row in enumerate(doc.items, start=1):
		row.idx = idx
		row.qty = -wanted[row.sales_invoice_item]
		row.stock_qty = flt(row.qty * flt(row.conversion_factor or 1))
		if warehouse:
			row.warehouse = warehouse  # the goods are handed in at this store
	doc.pos_profile = pos_profile
	doc.is_pos = 1
	doc.is_created_using_pos = 1
	doc.retail_web_register = 1
	doc.disable_rounded_total = 1  # only cash is rounded, see below
	doc.rounded_total = doc.base_rounded_total = doc.rounding_adjustment = doc.base_rounding_adjustment = 0
	doc.update_stock = cint(original.update_stock)
	doc.write_off_amount = doc.base_write_off_amount = 0
	doc.payments = []
	if flt(original.discount_amount) and not flt(original.additional_discount_percentage) and flt(original.total):
		# A discount in dollars was given on the whole sale. Take back only its share.
		returned = sum(flt(row.rate) * abs(flt(row.qty)) for row in doc.items)
		doc.discount_amount = -flt(flt(original.discount_amount) * min(returned / flt(original.total), 1), 2)
	doc.run_method("calculate_taxes_and_totals")
	return original, doc


def credit_of(doc) -> float:
	return money(abs(flt(doc.grand_total)))


def refund_modes(original, pos_profile: str) -> list[dict]:
	"""How the difference can be handed back. Cards are refunded in the Desk, where Helcim confirms it."""
	from retail_store.pos.cash import _profile_modes
	from retail_store.pos.gift_cards import get_expired_mode, get_mode_of_payment
	from retail_store.store_credit import get_mode_of_payment as store_credit_mode
	from retail_store.store_credit import is_walk_in_customer

	paid = {}
	for row in original.payments:
		paid[row.mode_of_payment] = flt(paid.get(row.mode_of_payment, 0) + flt(row.amount), 2)
	gift_modes = {get_mode_of_payment(), get_expired_mode()} - {None, ""}
	modes = []
	for mode in _profile_modes(pos_profile):
		name = mode["mode_of_payment"]
		if mode["is_cash"]:
			modes.append({"mode_of_payment": name, "is_cash": True})
		elif name in gift_modes and paid.get(name):
			modes.append({"mode_of_payment": name, "max": paid[name]})
		elif name == store_credit_mode() and not is_walk_in_customer(original.customer):
			modes.append({"mode_of_payment": name})
	# The way the customer paid comes first.
	modes.sort(key=lambda mode: not paid.get(mode["mode_of_payment"]))
	return modes


def _refund(doc, original, amount: float, mode_of_payment: str | None) -> dict:
	"""Add the refund rows for `amount`. Cash is rounded to the nickel, like a cash sale."""
	from retail_store.pos.cash_rounding import get_round_off_account, rounding_preview

	mode = next(
		(m for m in refund_modes(original, doc.pos_profile) if m["mode_of_payment"] == mode_of_payment), None
	)
	if not mode:
		frappe.throw(_("Choose how to refund {0}.").format(frappe.format_value(amount, {"fieldtype": "Currency"})))
	if mode.get("max") is not None and amount > mode["max"] + 0.009:
		frappe.throw(_("Only {0} of this sale was paid with {1}. Choose another way to refund.").format(mode["max"], mode_of_payment))
	given = amount
	if mode.get("is_cash"):
		preview = rounding_preview(amount, doc.company, doc.currency)
		given = preview["cash_due"]
		if preview["rounding_adjustment"]:
			# Not a write-off, like on a sale: ERPNext refuses a return that pays out more than its total.
			doc.additional_discount_percentage = 0  # the discount is worked out already
			doc.append(
				"taxes",
				{
					"charge_type": "Actual",
					"account_head": get_round_off_account(doc.company),
					"description": "Cash rounding",
					"tax_amount": -preview["rounding_adjustment"],
					"cost_center": frappe.get_cached_value("Company", doc.company, "round_off_cost_center")
					or frappe.get_cached_value("Company", doc.company, "cost_center"),
				},
			)
	if given:
		doc.append("payments", {"mode_of_payment": mode_of_payment, "amount": -given})
	return {"mode_of_payment": mode_of_payment, "amount": given}


def preview_exchange(data: dict) -> dict | None:
	"""The credit for the returned items of a cart, for its totals."""
	exchange = data.get("exchange")
	if not exchange:
		return None
	original, doc = build_return(exchange, data["pos_profile"])
	return {
		"original": original.name,
		"credit": credit_of(doc),
		"items": [
			{"row": row.sales_invoice_item, "item_name": row.item_name, "qty": row.qty, "amount": row.amount}
			for row in doc.items
		],
		"refund_modes": refund_modes(original, data["pos_profile"]),
	}


def submit_exchange(data: dict, shift) -> dict:
	"""Submit the return, and the sale of the new items when there are any. All of it or nothing."""
	from retail_store.pos.register import _build_invoice, _finish_sale, check_paid

	exchange = data["exchange"]
	original, ret = build_return(exchange, data["pos_profile"], for_update=True)
	credit = credit_of(ret)

	sale = None
	applied = 0.0
	if data.get("items"):
		sale = _build_invoice(data, draft_name=data.get("name"))
		check_paid(sale)
		applied = clearing_of(sale)
	refund = money(credit - applied)

	if applied:
		ret.append("payments", {"mode_of_payment": EXCHANGE_MODE, "amount": -applied})
	refunded = _refund(ret, original, refund, exchange.get("refund_mode")) if refund else None
	ret.retail_opening_entry = shift.name
	ret.run_method("calculate_taxes_and_totals")
	ret.insert()
	ret.submit()

	result = {"return_invoice": ret.name, "credit": credit, "applied": applied, "refund": refunded}
	if sale:
		result = {**_finish_sale(sale, shift), "exchange": result}
		_link(ret.name, sale.name)
		_link(sale.name, ret.name)
	else:
		result = {
			"name": ret.name,
			"doctype": SALE,
			"docstatus": ret.docstatus,
			"grand_total": ret.grand_total,
			"submitted": True,
			"exchange": result,
		}
	return result


def _link(name: str, other: str) -> None:
	frappe.db.set_value(SALE, name, "retail_exchange_ref", other, update_modified=False)


def clearing_of(doc) -> float:
	"""How much of a sale the returned items pay for."""
	return money(sum(flt(row.amount) for row in doc.payments or [] if row.mode_of_payment == EXCHANGE_MODE))


def split_exchange(credit, new_total):
	"""(applied to the new items, to refund, to collect)"""
	credit, new_total = money(abs(flt(credit))), money(abs(flt(new_total)))
	applied = min(credit, new_total)
	return applied, money(credit - applied), money(new_total - applied)
