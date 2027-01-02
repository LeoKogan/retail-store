"""Gift cards for the web register.

ERPNext has no gift card DocType, so this app adds Gift Card (the card and
its balance) and Gift Card Entry (the ledger). Redeeming a card at the till
is a Mode of Payment, the same pattern as store credit: the liability
account is reduced when the card is spent.

Expired Gift Card is a separate Mode of Payment when the POS Profile lists
it. That button can redeem a card whose expiry date has passed.
"""

from __future__ import annotations

import frappe
from frappe import _
from frappe.query_builder.functions import Sum
from frappe.utils import cint, flt, getdate, nowdate, today

from retail_store.pos.access import parse_json, require_catalog, require_till

CARD = "Gift Card"
ENTRY = "Gift Card Entry"
SETTINGS = "Retail Store Settings"


def get_mode_of_payment() -> str | None:
	if not frappe.get_meta(SETTINGS).has_field("gift_card_mode_of_payment"):
		return None
	return frappe.db.get_single_value(SETTINGS, "gift_card_mode_of_payment")


def get_expired_mode() -> str | None:
	if not frappe.get_meta(SETTINGS).has_field("expired_gift_card_mode_of_payment"):
		return None
	return frappe.db.get_single_value(SETTINGS, "expired_gift_card_mode_of_payment")


def get_balance(card_name: str, for_update: bool = False) -> float:
	entry = frappe.qb.DocType(ENTRY)
	query = (
		frappe.qb.from_(entry)
		.select(Sum(entry.amount))
		.where((entry.gift_card == card_name) & (entry.docstatus == 1))
	)
	if for_update:
		query = query.for_update()
	return flt(query.run()[0][0], 2)


def find_card(code: str):
	code = (code or "").strip()
	if not code:
		frappe.throw(_("Enter the gift card number."))
	name = frappe.db.get_value(CARD, {"card_code": code}, "name") or (
		code if frappe.db.exists(CARD, code) else None
	)
	if not name:
		frappe.throw(_("Gift card {0} was not found.").format(frappe.bold(code)))
	return frappe.get_doc(CARD, name)


def card_is_expired(card) -> bool:
	if card.status == "Expired":
		return True
	if card.expiry_date and getdate(card.expiry_date) < getdate(nowdate()):
		return True
	return False


def refresh_card_balance(card_name: str) -> float:
	balance = get_balance(card_name)
	status = frappe.db.get_value(CARD, card_name, "status")
	updates = {"current_balance": balance}
	if balance <= 0 and status == "Active":
		updates["status"] = "Redeemed"
	frappe.db.set_value(CARD, card_name, updates, update_modified=False)
	return balance


def make_entry(gift_card, amount, entry_type, reference_doctype=None, reference_name=None, remarks=None):
	doc = frappe.get_doc(
		{
			"doctype": ENTRY,
			"gift_card": gift_card,
			"amount": flt(amount, 2),
			"entry_type": entry_type,
			"posting_date": today(),
			"reference_doctype": reference_doctype,
			"reference_name": reference_name,
			"remarks": remarks,
		}
	)
	doc.flags.ignore_permissions = True
	doc.flags.ignore_links = True  # a cancelled invoice is a reference too
	doc.insert()
	doc.submit()
	refresh_card_balance(gift_card)
	return doc


@frappe.whitelist()
def lookup_gift_card(code: str, allow_expired: int | str = 0) -> dict:
	require_till()
	card = find_card(code)
	expired = card_is_expired(card)
	if card.status == "Cancelled":
		frappe.throw(_("Gift card {0} is cancelled.").format(card.card_code))
	if expired and not cint(allow_expired):
		frappe.throw(
			_("Gift card {0} has expired. Use Expired Gift Card if you are accepting it.").format(card.card_code)
		)
	balance = get_balance(card.name)
	return {
		"name": card.name,
		"card_code": card.card_code,
		"balance": balance,
		"status": "Expired" if expired else card.status,
		"expiry_date": str(card.expiry_date) if card.expiry_date else None,
		"customer": card.customer,
	}


@frappe.whitelist()
def list_gift_cards(search: str | None = None, limit: int = 50) -> list[dict]:
	require_catalog()
	filters = {}
	or_filters = None
	if search:
		or_filters = [
			["card_code", "like", f"%{search}%"],
			["customer", "like", f"%{search}%"],
			["name", "like", f"%{search}%"],
		]
	rows = frappe.get_all(
		CARD,
		filters=filters,
		or_filters=or_filters,
		fields=[
			"name",
			"card_code",
			"status",
			"current_balance",
			"initial_value",
			"customer",
			"expiry_date",
			"company",
			"creation",
		],
		order_by="modified desc",
		limit=cint(limit) or 50,
	)
	for row in rows:
		row["current_balance"] = get_balance(row["name"])
	return rows


@frappe.whitelist(methods=["POST"])
def issue_gift_card(
	card_code: str,
	amount,
	company: str | None = None,
	customer: str | None = None,
	expiry_date: str | None = None,
) -> dict:
	"""Create a card and post the opening balance. Managers only."""
	require_catalog(write=True)
	card_code = (card_code or "").strip()
	amount = flt(amount, 2)
	if not card_code:
		frappe.throw(_("Enter a gift card number."))
	if amount <= 0:
		frappe.throw(_("Gift card amount must be greater than zero."))
	if frappe.db.exists(CARD, {"card_code": card_code}):
		frappe.throw(_("Gift card {0} already exists.").format(card_code))
	company = company or frappe.db.get_single_value("Global Defaults", "default_company")
	card = frappe.get_doc(
		{
			"doctype": CARD,
			"card_code": card_code,
			"company": company,
			"customer": customer,
			"expiry_date": expiry_date,
			"initial_value": amount,
			"current_balance": amount,
			"status": "Active",
			"issued_on": today(),
		}
	)
	card.insert()
	make_entry(card.name, amount, "Issue", remarks=_("Issued"))
	return lookup_gift_card(card.card_code, allow_expired=1)


def payments_with_gift_cards(doc) -> list:
	mode = get_mode_of_payment()
	expired_mode = get_expired_mode()
	rows = []
	for row in doc.get("payments") or []:
		if flt(row.amount) <= 0:
			continue
		if row.mode_of_payment in {mode, expired_mode} or row.get("gift_card"):
			rows.append(row)
	return rows


def _find_cards_to_refund(doc) -> None:
	"""ERPNext's return doesn't copy the card numbers, so take them from the sale."""
	modes = {get_mode_of_payment(), get_expired_mode()} - {None, ""}
	rows = [row for row in doc.get("payments") or [] if row.mode_of_payment in modes and flt(row.amount) < 0]
	if not rows:
		return
	used = []
	if doc.get("return_against"):
		used = frappe.get_all(
			"Sales Invoice Payment",
			filters={"parenttype": doc.doctype, "parent": doc.return_against, "gift_card": ["is", "set"]},
			fields=["mode_of_payment", "gift_card"],
			order_by="idx asc",
		)
	for row in rows:
		if not row.get("gift_card"):
			match = next((u for u in used if u.mode_of_payment == row.mode_of_payment), None)
			if match:
				used.remove(match)
				row.gift_card = match.gift_card
		if not row.get("gift_card"):
			frappe.throw(_("Enter the gift card number to refund to."))


def validate_invoice(doc, method=None) -> None:
	"""Refuse a gift card tender the card cannot cover."""
	if doc.doctype not in ("POS Invoice", "Sales Invoice"):
		return
	if cint(doc.get("is_return")):
		_find_cards_to_refund(doc)
		return
	for row in payments_with_gift_cards(doc):
		code = row.get("gift_card")
		if not code:
			frappe.throw(_("Enter the gift card number for the {0} payment.").format(row.mode_of_payment))
		card = find_card(code)
		allow_expired = row.mode_of_payment == get_expired_mode()
		if card_is_expired(card) and not allow_expired:
			frappe.throw(_("Gift card {0} has expired.").format(card.card_code))
		if card.status == "Cancelled":
			frappe.throw(_("Gift card {0} is cancelled.").format(card.card_code))
		frappe.db.get_value(CARD, card.name, "name", for_update=True)
		balance = get_balance(card.name)
		if flt(row.amount) - balance > 0.009:
			frappe.throw(
				_("Gift card {0} only has {1} left.").format(card.card_code, frappe.utils.fmt_money(balance))
			)


def on_submit_invoice(doc, method=None) -> None:
	if doc.doctype not in ("POS Invoice", "Sales Invoice"):
		return
	if cint(doc.get("is_return")):
		for row in doc.get("payments") or []:
			if row.get("gift_card") and flt(row.amount) < 0:
				card = find_card(row.gift_card)
				make_entry(
					card.name,
					-flt(row.amount, 2),
					"Adjust",
					reference_doctype=doc.doctype,
					reference_name=doc.name,
					remarks=_("Refunded on {0}").format(doc.name),
				)
				if card.status == "Redeemed":
					frappe.db.set_value(CARD, card.name, "status", "Active", update_modified=False)
		return
	for row in payments_with_gift_cards(doc):
		card = find_card(row.get("gift_card"))
		make_entry(
			card.name,
			-flt(row.amount, 2),
			"Redeem",
			reference_doctype=doc.doctype,
			reference_name=doc.name,
			remarks=_("Redeemed on {0}").format(doc.name),
		)


def keep_entries(doc) -> None:
	"""The cards' ledger keeps pointing at a cancelled invoice, so it mustn't stop the cancelling."""
	doc.ignore_linked_doctypes = [*(doc.get("ignore_linked_doctypes") or []), ENTRY]


def on_cancel_invoice(doc, method=None) -> None:
	if doc.doctype not in ("POS Invoice", "Sales Invoice"):
		return
	entries = frappe.get_all(
		ENTRY,
		filters={
			"reference_doctype": doc.doctype,
			"reference_name": doc.name,
			"entry_type": ["in", ["Redeem", "Adjust"]],
			"docstatus": 1,
		},
		fields=["name", "gift_card", "amount"],
	)
	keep_entries(doc)
	# Cards that were sold or returned here are handled in gift_card_sales.py.
	sold = {row.get("retail_gift_card") for row in doc.get("items") or []}
	for entry in entries:
		if entry.gift_card in sold:
			continue
		make_entry(
			entry.gift_card,
			-flt(entry.amount, 2),
			"Adjust",
			reference_doctype=doc.doctype,
			reference_name=doc.name,
			remarks=_("Returned after {0} was cancelled").format(doc.name),
		)


@frappe.whitelist()
def gift_card_modes() -> dict:
	require_till()
	return {"gift_card": get_mode_of_payment(), "expired_gift_card": get_expired_mode()}
