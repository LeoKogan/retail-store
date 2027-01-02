"""Selling gift cards on the web register.

A sold gift card is a line on the Sales Invoice, for the item Gift Card, with the card number in
retail_gift_card. The line is not a sale of goods yet: its amount goes to the liability account
of the gift card payment method, the same account that is reduced when the card is spent. So:

* no tax is charged on it (GST is charged on what the card buys later),
* it can't be discounted, and earns no loyalty points,
* it doesn't count for sales goals and commissions. What the card buys does.

Submitting the sale makes the card usable. Returning or cancelling it takes the card back, as
long as nothing was spent from it.
"""

from __future__ import annotations

import re
import secrets

import frappe
from frappe import _
from frappe.query_builder.functions import Sum
from frappe.utils import cint, flt, today

from retail_store.backfill import MARKER
from retail_store.pos.access import require_till
from retail_store.pos.gift_cards import (
	CARD,
	ENTRY,
	SETTINGS,
	get_balance,
	get_expired_mode,
	get_mode_of_payment,
	keep_entries,
	make_entry,
	number_from_scan,
	payments_with_gift_cards,
)

ITEM_CODE = "GIFT-CARD"
ITEM_GROUP = "Gift Cards"
GIVEN_ACCOUNT = "Gift Cards Given"
TAX_TEMPLATE = "Gift Card, No Tax"
FIELD = "retail_gift_card"
SALE = "Sales Invoice"
NUMBER = re.compile(r"[A-Za-z0-9-]{4,40}")


# Setup


def get_gift_card_item() -> str | None:
	if not frappe.get_meta(SETTINGS).has_field("gift_card_item"):
		return None
	return frappe.db.get_single_value(SETTINGS, "gift_card_item")


def get_account(company: str) -> str | None:
	"""What the store owes on gift cards."""
	mode = get_mode_of_payment()
	return mode and frappe.db.get_value(
		"Mode of Payment Account", {"parent": mode, "company": company}, "default_account"
	)


def can_sell(company: str) -> bool:
	return bool(get_account(company))


def ensure_item() -> str:
	"""The item on the invoice line. Made at the first sale on sites that were set up before it existed."""
	item = get_gift_card_item()
	if item:
		return item
	if not frappe.db.exists("Item", ITEM_CODE):
		if not frappe.db.exists("Item Group", ITEM_GROUP):
			root = frappe.db.get_value("Item Group", {"is_group": 1, "parent_item_group": ("in", ("", None))}, "name")
			frappe.get_doc(
				{"doctype": "Item Group", "item_group_name": ITEM_GROUP, "parent_item_group": root, "is_group": 0}
			).insert(ignore_permissions=True)
		frappe.get_doc(
			{
				"doctype": "Item",
				"item_code": ITEM_CODE,
				"item_name": "Gift Card",
				"item_group": ITEM_GROUP,
				"stock_uom": frappe.db.get_single_value("Stock Settings", "stock_uom") or "Nos",
				"is_stock_item": 0,
				"is_sales_item": 1,
				"is_purchase_item": 0,
			}
		).insert(ignore_permissions=True)
	elif frappe.db.get_value("Item", ITEM_CODE, "is_stock_item"):
		frappe.throw(
			_("Item {0} is a stock item, so it can't be used to sell gift cards. Choose another Gift Card Item in Retail Store Settings.").format(ITEM_CODE)
		)
	frappe.db.set_single_value(SETTINGS, "gift_card_item", ITEM_CODE)
	return ITEM_CODE


def _tax_template(company: str, accounts: list[str]) -> str | None:
	"""0% for every tax of the sale. Taxes that were added later are added here too."""
	if not accounts:
		return None
	name = frappe.db.get_value("Item Tax Template", {"title": TAX_TEMPLATE, "company": company}, "name")
	doc = (
		frappe.get_doc("Item Tax Template", name)
		if name
		else frappe.get_doc({"doctype": "Item Tax Template", "title": TAX_TEMPLATE, "company": company})
	)
	present = {row.tax_type for row in doc.taxes}
	missing = [account for account in dict.fromkeys(accounts) if account not in present]
	if missing:
		for account in missing:
			doc.append("taxes", {"tax_type": account, "tax_rate": 0})
		doc.save(ignore_permissions=True)
	return doc.name


# The cart


def gift_rows(doc) -> list:
	"""Lines that sell, or on a return take back, a gift card."""
	if doc.doctype not in (SALE, "POS Invoice") or cint(doc.get(MARKER)):
		return []
	item = get_gift_card_item()
	return [
		row for row in doc.get("items") or [] if row.get(FIELD) or (item and row.get("item_code") == item)
	]


def prepare_cart(data: dict, company: str) -> None:
	"""Gift card lines as the server wants them, whatever the page sent."""
	item = None
	for row in data.get("items") or []:
		if not row.get("gift_card") and (not row.get("item_code") or row["item_code"] != get_gift_card_item()):
			continue
		if not can_sell(company):
			frappe.throw(
				_("Gift cards aren't set up for {0}. A manager can do it in Retail Store Settings > Set Up > Set Up Gift Cards.").format(company)
			)
		item = item or ensure_item()
		row.update(
			item_code=item,
			gift_card=check_number(row.get("gift_card")),
			line_edited=1,  # its price is what the cashier typed
			line_discount_type="$",
			discount_amount=0,
			discount_percentage=0,
		)


def prepare_rows(doc, method=None) -> None:
	"""Account and tax of gift card lines. Also runs before each save."""
	if cint(doc.get("is_return")):
		return  # copied from the sale
	rows = gift_rows(doc)
	if not rows:
		return
	account = get_account(doc.company)
	if not account:
		return  # refused in validate_invoice
	template = _tax_template(
		doc.company,
		[tax.account_head for tax in doc.get("taxes") or [] if tax.account_head and tax.charge_type != "Actual"],
	)
	for row in rows:
		row.income_account = account
		if template:
			row.item_tax_template = template


# Card numbers


def check_number(code) -> str:
	code = number_from_scan(code)
	if not code:
		frappe.throw(_("Enter or scan the number of the gift card."))
	if not NUMBER.fullmatch(code):
		frappe.throw(_("A gift card number has 4 to 40 letters, digits or dashes."))
	return code


def _refuse_used_number(code: str, company: str) -> None:
	"""A card that was taken back can be sold again. Any other card in the system can't."""
	card = frappe.db.get_value(CARD, {"card_code": code}, ["name", "status", "company"], as_dict=True, for_update=True)
	if card and (card.status != "Cancelled" or card.company != company or get_balance(card.name)):
		frappe.throw(
			_("Gift card {0} is already in use. Use another card.").format(frappe.bold(code)),
			title=_("Card already in use"),
		)


@frappe.whitelist()
def check_new_card(code: str, company: str) -> str:
	require_till()
	code = check_number(code)
	_refuse_used_number(code, company)
	return code


@frappe.whitelist()
def new_card_number() -> str:
	"""For a store without printed cards. Random, so nobody can guess a card that has money on it."""
	require_till()
	while True:
		code = str(secrets.randbelow(9 * 10**15) + 10**15)
		if not frappe.db.exists(CARD, {"card_code": code}):
			return code


# The invoice


def validate_invoice(doc, method=None) -> None:
	rows = gift_rows(doc)
	if not rows:
		return
	if doc.doctype != SALE:
		frappe.throw(_("Gift cards can only be sold on the web register."))
	if cint(doc.get("is_return")):
		_validate_return(doc, rows)
		return

	item = get_gift_card_item()
	account = get_account(doc.company)
	if not account:
		frappe.throw(_("Set up gift cards in Retail Store Settings before selling them."))
	if not cint(doc.get("is_pos")):
		frappe.throw(_("A gift card has to be paid in full at the register. It can't go on account or on layaway."))
	seen = set()
	for row in rows:
		if row.item_code != item:
			frappe.throw(_("Only the item {0} can have a gift card number.").format(item))
		code = check_number(row.get(FIELD))
		row.set(FIELD, code)
		if code.casefold() in seen:
			frappe.throw(_("Gift card {0} is on this sale twice.").format(frappe.bold(code)))
		seen.add(code.casefold())
		_refuse_used_number(code, doc.company)
		if flt(row.qty) != 1:
			frappe.throw(_("Each gift card needs a line of its own, with its own number."))
		if flt(row.amount) <= 0:
			frappe.throw(_("Enter an amount greater than 0 for gift card {0}.").format(frappe.bold(code)))
		if abs(flt(row.net_amount, 2) - flt(row.price_list_rate or row.rate, 2)) > 0.001:
			frappe.throw(
				_("Gift cards can't be discounted. Take the discount off, or sell the gift card in a separate sale."),
				title=_("Discount on a gift card"),
			)

	sold = sum(flt(row.amount) for row in rows)
	by_card = sum(flt(row.amount) for row in payments_with_gift_cards(doc))
	if by_card and by_card + sold - flt(doc.grand_total) > 0.009:
		frappe.throw(_("A gift card can't be bought with another gift card."))


def _validate_return(doc, rows) -> None:
	"""Only a card that still has all its money can come back."""
	for row in rows:
		if row.get("sales_invoice_item"):
			row.set(FIELD, frappe.db.get_value("Sales Invoice Item", row.sales_invoice_item, FIELD))
		if not row.get(FIELD):
			frappe.throw(_("Return a gift card from the sale it was sold on."))
		_check_untouched(row.get(FIELD), abs(flt(row.amount)))


def _check_untouched(code: str, amount: float) -> str:
	card = frappe.db.get_value(CARD, {"card_code": code}, ["name", "status"], as_dict=True, for_update=True)
	if not card or card.status == "Cancelled":
		frappe.throw(_("Gift card {0} was already taken back.").format(frappe.bold(code)))
	balance = get_balance(card.name)
	if abs(balance - flt(amount, 2)) > 0.009:
		frappe.throw(
			_("Gift card {0} was sold for {1} and has {2} on it now, so it can't be taken back.").format(
				frappe.bold(code), frappe.utils.fmt_money(amount, 2), frappe.utils.fmt_money(balance, 2)
			),
			title=_("Gift card already used"),
		)
	return card.name


def on_submit_invoice(doc, method=None) -> None:
	for row in gift_rows(doc):
		if cint(doc.get("is_return")):
			card = _check_untouched(row.get(FIELD), abs(flt(row.amount)))
			_take_back(card, abs(flt(row.amount)), doc, _("Taken back on {0}").format(doc.name))
		else:
			_activate(row.get(FIELD), flt(row.amount, 2), doc, _("Sold on {0}").format(doc.name))


def _activate(code: str, amount: float, doc, remarks: str, entry_type="Issue") -> None:
	from retail_store.store_credit import is_walk_in_customer

	_refuse_used_number(code, doc.company)
	customer = None if is_walk_in_customer(doc.customer) else doc.customer
	open_card(code, amount, doc.company, customer, SALE, doc.name, remarks, entry_type)


def open_card(
	code, amount, company, customer, reference_doctype, reference_name, remarks, entry_type="Issue", expiry_date=None
) -> None:
	"""Put the value on a new card, or on one that was taken back. The caller checks the number."""
	name = frappe.db.get_value(CARD, {"card_code": code}, "name")
	card = frappe.get_doc(CARD, name) if name else frappe.new_doc(CARD)
	card.update(
		{
			"card_code": card.card_code or code,
			"company": company,
			"customer": customer,
			"expiry_date": expiry_date,
			"initial_value": amount,
			"current_balance": amount,
			"status": "Active",
			"issued_on": today(),
		}
	)
	card.save(ignore_permissions=True)
	make_entry(card.name, amount, entry_type, reference_doctype, reference_name, remarks)


# Cards given out without a sale


def _given_account(company: str) -> str:
	"""The cost of cards nobody paid for. Made at the first one, unless the settings name an account."""
	account = frappe.db.get_single_value(SETTINGS, "gift_card_offset_account")
	if account and frappe.db.get_value("Account", account, "company") == company:
		return account
	from retail_store.store_credit_setup import _ensure_account

	return _ensure_account(company, GIVEN_ACCOUNT, "Expense", "Indirect Expenses", ignore_permissions=True)


def post_given_card(code: str, amount: float, company: str) -> str:
	owed = get_account(company)
	if not owed:
		frappe.throw(
			_("Gift cards aren't set up for {0}. A manager can do it in Retail Store Settings > Set Up > Set Up Gift Cards.").format(company)
		)
	cost_center = frappe.get_cached_value("Company", company, "cost_center")
	entry = frappe.get_doc(
		{
			"doctype": "Journal Entry",
			"voucher_type": "Journal Entry",
			"company": company,
			"posting_date": today(),
			"user_remark": _("Gift card {0} issued without a sale").format(code),
			"accounts": [
				{"account": _given_account(company), "debit_in_account_currency": amount, "cost_center": cost_center},
				{"account": owed, "credit_in_account_currency": amount, "cost_center": cost_center},
			],
		}
	)
	entry.flags.ignore_permissions = True
	entry.insert()
	entry.submit()
	return entry.name


def _take_back(card: str, amount: float, doc, remarks: str) -> None:
	make_entry(card, -flt(amount, 2), "Adjust", SALE, doc.name, remarks)
	frappe.db.set_value(CARD, card, "status", "Cancelled", update_modified=False)


def before_cancel_invoice(doc, method=None) -> None:
	"""Cancelling a sale takes its cards back, cancelling a return gives them out again."""
	for row in gift_rows(doc):
		if not row.get(FIELD):
			continue
		if cint(doc.get("is_return")):
			_refuse_used_number(row.get(FIELD), doc.company)
		else:
			_check_untouched(row.get(FIELD), flt(row.amount))


def on_cancel_invoice(doc, method=None) -> None:
	for row in gift_rows(doc):
		code = row.get(FIELD)
		if not code:
			continue
		keep_entries(doc)
		remarks = _("{0} was cancelled").format(doc.name)
		if cint(doc.get("is_return")):
			_activate(code, abs(flt(row.amount, 2)), doc, remarks, entry_type="Adjust")
		else:
			_take_back(_check_untouched(code, flt(row.amount)), flt(row.amount), doc, remarks)


# Reports: a sold gift card is money owed to the customer, not a sale


def liability_accounts() -> list[str]:
	"""By account, so that gift cards on imported past sales are left out as well."""
	modes = [mode for mode in (get_mode_of_payment(), get_expired_mode()) if mode]
	if not modes:
		return []
	return frappe.get_all(
		"Mode of Payment Account",
		filters={"parent": ("in", modes), "default_account": ("is", "set")},
		pluck="default_account",
		distinct=True,
		order_by=None,
	)


def without_gift_cards(query, item):
	"""Leave the gift card lines out of a query on Sales Invoice Item."""
	accounts = liability_accounts()
	if not accounts:
		return query
	return query.where(item.income_account.isnull() | item.income_account.notin(accounts))


def gift_card_amounts(invoices, doctype=SALE) -> dict[str, float]:
	"""{invoice: net amount of the gift cards on it}, minus on a return."""
	accounts = liability_accounts() if doctype == SALE and invoices else []
	if not accounts:
		return {}
	item = frappe.qb.DocType("Sales Invoice Item")
	amounts = {}
	invoices = list(invoices)
	for start in range(0, len(invoices), 1000):
		rows = (
			frappe.qb.from_(item)
			.select(item.parent, Sum(item.base_net_amount))
			.where(item.parent.isin(invoices[start : start + 1000]) & item.income_account.isin(accounts))
			.groupby(item.parent)
		).run()
		amounts.update({name: flt(amount, 2) for name, amount in rows})
	return amounts


def take_gift_cards_off(rows, doctype=SALE):
	"""Lower base_net_total of invoice rows by the gift cards on them."""
	amounts = gift_card_amounts([row.name for row in rows], doctype)
	for row in rows:
		if row.name in amounts:
			row.base_net_total = flt(flt(row.base_net_total) - amounts[row.name], 2)
	return rows
