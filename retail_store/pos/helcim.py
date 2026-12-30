"""Card payments on the web register, through the helcim_integration app.

Helcim's app owns the terminal conversation and writes the approved amount onto the draft
invoice. This module starts a charge on a saved draft, reports its state, and makes sure that
a card row counts only when Helcim approved that exact charge on this sale.
"""

from __future__ import annotations

import frappe
from frappe import _
from frappe.utils import cint, flt

from retail_store.pos.access import parse_json, require_till
from retail_store.pos.payments import money

SALE = "Sales Invoice"
TRANSACTION = "Helcim Transaction"
OPEN_STATUSES = ("Pending", "Timed Out")
DEFAULT_TIMEOUT_SECONDS = 30
GRACE_SECONDS = 3


def card_mode() -> str | None:
	if not frappe.db.exists("DocType", "Helcim Settings"):
		return None
	if not frappe.db.get_single_value("Helcim Settings", "enabled"):
		return None
	return frappe.db.get_single_value("Helcim Settings", "mode_of_payment") or None


def is_card_mode(mode) -> bool:
	return bool(mode) and mode == card_mode()


def timeout_seconds() -> int:
	try:
		seconds = int(float(frappe.db.get_single_value("Helcim Settings", "timeout_seconds") or 0))
	except (TypeError, ValueError):
		return DEFAULT_TIMEOUT_SECONDS
	return seconds if seconds > 0 else DEFAULT_TIMEOUT_SECONDS


def _api():
	from helcim_integration.api import pos as helcim_pos

	return helcim_pos


def verify_card_row(row, invoice_name) -> None:
	"""A card row counts only when Helcim approved this charge for this sale, for this amount."""
	transaction = row.get("helcim_transaction")
	if not transaction or not invoice_name:
		frappe.throw(_("A card payment needs an approved Helcim transaction."), title=_("Payment not taken"))
	data = frappe.db.get_value(TRANSACTION, transaction, ["status", "amount", "invoice"], as_dict=True)
	if not data or data.status != "Approved" or data.invoice != invoice_name:
		frappe.throw(_("This card payment was not approved for this sale."), title=_("Payment not taken"))
	if abs(flt(data.amount) - money(row.get("amount"))) > 0.009:
		frappe.throw(_("The card amount does not match the approved Helcim charge."), title=_("Payment not taken"))


def assert_no_open_card_attempts(invoice_name) -> None:
	if not frappe.db.exists("DocType", TRANSACTION):
		return  # the Helcim app is optional
	if frappe.get_all(TRANSACTION, filters={"invoice": invoice_name, "status": ["in", list(OPEN_STATUSES)]}, limit=1):
		frappe.throw(
			_("A card payment on this sale is still open. Wait for the terminal, or check the card status."),
			title=_("Card payment open"),
		)


@frappe.whitelist(methods=["POST"])
def start_card_payment(cart=None, amount=None) -> dict:
	"""Save the sale as a draft and send the charge to the register's reader."""
	from retail_store.pos.register import _build_invoice, _invoice_payload, _need_shift

	require_till()
	mode = card_mode()
	if not mode:
		frappe.throw(_("Card payments are not set up for this register."))
	data = parse_json(cart, {})
	charge = money(amount)
	if charge <= 0:
		frappe.throw(_("Enter an amount greater than 0."))
	_need_shift(data.get("pos_profile"))
	if any(is_card_mode(pay.get("mode_of_payment")) for pay in data.get("payments") or []):
		frappe.throw(_("This sale already has a card payment. Take the rest in cash or gift card."))

	doc = _build_invoice(data, draft_name=data.get("name"))
	if charge > money(_invoice_payload(doc)["remaining"]) + 0.009:
		frappe.throw(_("The card amount is more than the balance."))
	doc.save()

	result = _api().start_purchase(doc.name, charge, invoice_doctype=SALE)
	return {**result, "name": doc.name, "timeout_seconds": timeout_seconds() + GRACE_SECONDS}


@frappe.whitelist()
def poll_card_payment(transaction, cart=None, final=0) -> dict:
	"""Read the card attempt. On approval the sale is returned with its card row."""
	from retail_store.pos.register import _invoice_payload

	require_till()
	api = _api()
	status = api.recheck_transaction(transaction) if cint(final) else api.get_status(transaction)
	if status.get("status") == "Approved" and status.get("invoice"):
		invoice = frappe.get_doc(SALE, status["invoice"])
		payload = _invoice_payload(invoice)
		payload.update(
			{
				"card_status": "Approved",
				"transaction": transaction,
				"settled": payload["remaining"] == 0,
			}
		)
		return payload
	return {**status, "card_status": status.get("status")}


@frappe.whitelist(methods=["POST"])
def end_card_wait(transaction, reason="timeout") -> dict:
	"""Recheck Helcim when waiting ends. Never cancels the reader."""
	require_till()
	return {**_api().recheck_transaction(transaction), "reason": reason}


@frappe.whitelist(methods=["POST"])
def mark_card_payment_cancelled(transaction, reader_cancelled=0) -> dict:
	"""Cancel an unresolved card attempt. A final Helcim recheck runs first: an approval is recorded, never cancelled."""
	require_till()
	if not cint(reader_cancelled):
		frappe.throw(_("Confirm that you pressed Cancel on the card reader and it is back to idle."))
	status = _api().recheck_transaction(transaction)
	if status.get("status") == "Approved":
		return {**status, "card_status": "Approved"}
	doc = frappe.get_doc(TRANSACTION, transaction)
	doc.db_set("status", "Cancelled", update_modified=False)
	doc.add_comment(
		"Info",
		_("Cancelled at the register by {0} after the reader was confirmed idle.").format(frappe.session.user),
	)
	return {"transaction": transaction, "card_status": "Cancelled"}
