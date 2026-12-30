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
NO_CHARGE_STATUSES = ("Declined", "Cancelled")
UNKNOWN_CARD_MESSAGE = "Card timed out"
DEFAULT_TIMEOUT_SECONDS = 30


def card_mode() -> str | None:
	if not frappe.db.exists("DocType", "Helcim Settings"):
		return None
	if not frappe.db.get_single_value("Helcim Settings", "enabled"):
		return None
	return frappe.db.get_single_value("Helcim Settings", "mode_of_payment") or None


def is_card_mode(mode) -> bool:
	return bool(mode) and mode == card_mode()


def timeout_seconds() -> int:
	if not frappe.db.exists("DocType", "Helcim Settings"):
		return DEFAULT_TIMEOUT_SECONDS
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


def _purchases(invoice_name) -> list:
	if not invoice_name or not frappe.db.exists("DocType", TRANSACTION):
		return []  # the Helcim app is optional
	return frappe.get_all(
		TRANSACTION,
		filters={"invoice": invoice_name, "invoice_doctype": SALE, "transaction_type": "Purchase"},
		fields=["name", "status", "amount"],
		order_by="creation desc",
		limit_page_length=0,
	)


def has_live_card_attempt(invoice_name) -> bool:
	"""A card was charged, or is still pending. Timed Out is not live once it is not approved."""
	return any(row.status in ("Approved", "Pending") for row in _purchases(invoice_name))



def assert_discard_card_attempts(invoice_name) -> None:
	"""A draft may be discarded after a timed-out or cancelled attempt, never if a charge is approved or pending."""
	for row in _purchases(invoice_name):
		if row.status == "Approved":
			frappe.throw(_("A card payment was approved for this sale, so it cannot be discarded."), title=_("Card payment on this sale"))
		if row.status == "Pending":
			frappe.throw(_("A card payment is still waiting on the reader, so this sale cannot be discarded."), title=_("Card payment open"))
		if row.status == "Timed Out":
			from retail_store.pos.helcim_manual_cancel import _lookup
			try:
				checked = _lookup(row.name)
			except Exception:
				frappe.throw(_("Could not check Helcim, so this sale was not discarded."))
			if checked.get("status") == "Approved":
				frappe.throw(_("A card payment was approved for this sale, so it cannot be discarded."), title=_("Card payment on this sale"))
			if checked.get("status") == "Pending":
				frappe.throw(_("The card reader is still busy, so this sale cannot be discarded."))

def assert_no_live_card_attempt(invoice_name) -> None:
	if has_live_card_attempt(invoice_name):
		frappe.throw(
			_("A card was charged for this sale, or may still be. Finish the sale, or ask a manager to refund the card first."),
			title=_("Card payment on this sale"),
		)


def assert_no_open_card_attempts(invoice_name, payments=None) -> None:
	"""Before a sale is submitted: nothing is open, and every approved charge is in its payments."""
	recorded = {row.get("helcim_transaction") for row in payments or []}
	for row in _purchases(invoice_name):
		if row.status in OPEN_STATUSES:
			frappe.throw(
				_("A card payment on this sale is still open. Wait for the terminal, or check the card status."),
				title=_("Card payment open"),
			)
		if payments is not None and row.status == "Approved" and row.name not in recorded:
			frappe.throw(
				_("A card payment of {0} was approved for this sale but isn't in its payments. Choose the card payment again to add it. The card won't be charged twice.").format(
					frappe.format_value(row.amount, {"fieldtype": "Currency"})
				),
				title=_("Card payment missing"),
			)


def _previous_attempt(data) -> dict | None:
	"""Settle earlier attempts on this sale before the reader is asked again."""
	from retail_store.pos.register import _get_draft

	if not data.get("name"):
		return None
	attempts = _purchases(data["name"])
	if not attempts:
		return None
	_get_draft(data["name"])
	for attempt in attempts:
		from retail_store.pos.helcim_manual_cancel import _lookup
		try:
			status = _lookup(attempt.name)
		except Exception:
			return {
				"status": "Timed Out",
				"transaction": attempt.name,
				"invoice": data["name"],
				"retry_blocked": True,
				"timed_out": True,
				"message": _("Could not check Helcim. The card was not sent again."),
			}
		state = status.get("status")
		if state == "Approved":
			return {
				**_result(attempt.name, status),
				"previous_approved": True,
				"message": _("Previous card attempt was approved, payment recorded."),
			}
		if state in ("Timed Out", "Cancelled", "Declined") or state in NO_CHARGE_STATUSES:
			continue
		if state not in ("Refunded", "Reversed"):
			return {
				"status": "Timed Out" if state == "Timed Out" else state,
				"transaction": attempt.name,
				"invoice": data["name"],
				"retry_blocked": True,
				"timed_out": True,
				"message": _("Card timed out. The reader is still busy, or the result is not confirmed."),
			}
	return None


@frappe.whitelist(methods=["POST"])
def start_card_payment(cart=None, amount=None) -> dict:
	"""Save the sale as a draft and send the charge to the register's reader."""
	from retail_store.pos.line_pricing import require_item_prices
	from retail_store.pos.register import _build_invoice, _hold, _invoice_payload, _need_shift

	require_till()
	mode = card_mode()
	if not mode:
		frappe.throw(_("Card payments are not set up for this register."))
	data = parse_json(cart, {})
	charge = money(amount)
	if charge <= 0:
		frappe.throw(_("Enter an amount greater than 0."))
	shift = _need_shift(data.get("pos_profile"))
	if any(is_card_mode(pay.get("mode_of_payment")) for pay in data.get("payments") or []):
		frappe.throw(_("This sale already has a card payment. Take the rest in cash or gift card."))
	previous = _previous_attempt(data)
	if previous:
		return previous

	doc = _build_invoice(data, draft_name=data.get("name"))
	require_item_prices(doc)
	if charge > money(_invoice_payload(doc)["remaining"]) + 0.009:
		frappe.throw(_("The card amount is more than the balance."))
	_hold(doc, shift, (data.get("device_id") or "").strip())
	doc.save()

	result = _api().start_purchase(doc.name, charge, invoice_doctype=SALE)
	return {**result, "name": doc.name, "invoice": doc.name, "timeout_seconds": timeout_seconds()}


def _result(transaction, status) -> dict:
	"""What the page shows for an attempt. On approval, the sale with its card row."""
	from retail_store.pos.register import _invoice_payload

	status = dict(status or {})
	state = status.get("status")
	if state != "Approved" or not status.get("invoice"):
		messages = {
			"Timed Out": _(UNKNOWN_CARD_MESSAGE),
			"Declined": _("Card declined. No charge."),
			"Cancelled": _("Card payment cancelled. No charge."),
		}
		message = messages.get(state) or status.get("message") or _("Waiting for card on terminal...")
		return {**status, "transaction": transaction, "message": message, "settled": False}

	invoice = frappe.get_doc(SALE, status["invoice"])
	charge = frappe.get_doc(TRANSACTION, transaction)
	if not _api()._payment_already_applied(invoice, charge):
		if cint(invoice.docstatus) or charge.get("orphan_approval"):
			frappe.throw(
				_("The card was approved, but the payment could not be recorded. Do not charge it again. Ask a manager to reconcile it.")
			)
		_api()._apply_payment_row(invoice, charge)
		invoice = frappe.get_doc(SALE, invoice.name)
	payload = _invoice_payload(invoice)
	payload.update(
		{
			"status": "Approved",
			"transaction": transaction,
			"invoice": invoice.name,
			"settled": payload["remaining"] == 0,
		}
	)
	return payload


@frappe.whitelist()
def poll_card_payment(transaction, cart=None, final=0) -> dict:
	"""Read the card attempt. On approval the sale is returned with its card row."""
	require_till()
	api = _api()
	status = api.recheck_transaction(transaction) if cint(final) else api.get_status(transaction)
	return {**_result(transaction, status), "timeout_seconds": timeout_seconds()}


@frappe.whitelist(methods=["POST"])
def end_card_wait(transaction, reason="timeout") -> dict:
	"""Recheck Helcim when waiting ends. Never cancels the reader."""
	require_till()
	return {**_result(transaction, _api().recheck_transaction(transaction)), "reason": reason}


@frappe.whitelist(methods=["POST"])
def resend_card_payment(transaction=None, cart=None, amount=None) -> dict:
	"""Send the same draft and amount again, only after Helcim confirms the previous attempt was not approved."""
	from retail_store.pos.helcim_manual_cancel import _lookup

	require_till()
	if not transaction:
		frappe.throw(_("No card attempt to send again."))
	try:
		checked = _lookup(transaction)
	except Exception as exc:
		frappe.throw(_("Could not check Helcim. The card was not sent again. {0}").format(str(exc)))
	if checked.get("status") == "Approved":
		recorded = _result(transaction, checked)
		recorded["previous_approved"] = True
		recorded["message"] = _("Previous card attempt was approved, payment recorded.")
		return recorded
	if checked.get("status") == "Pending":
		frappe.throw(_("The card reader is still busy. Wait, then send again."))
	if checked.get("status") not in ("Timed Out", "Cancelled", "Declined"):
		frappe.throw(_("The previous card attempt is not confirmed as unpaid, so it was not sent again."))

	data = parse_json(cart, {})
	invoice = checked.get("invoice") or frappe.db.get_value(TRANSACTION, transaction, "invoice")
	if invoice:
		data["name"] = invoice
	charge = money(amount if amount not in (None, "") else frappe.db.get_value(TRANSACTION, transaction, "amount"))
	return start_card_payment(cart=data, amount=charge)


@frappe.whitelist()
def open_card_attempt(pos_profile=None, device_id=None) -> dict | None:
	"""The open card-attempt draft for this register and cashier, if the cart was lost on reload."""
	require_till()
	if not frappe.db.exists("DocType", TRANSACTION):
		return None
	filters = {"invoice_doctype": SALE, "transaction_type": "Purchase", "status": ["in", ["Pending", "Timed Out"]]}
	rows = frappe.get_all(
		TRANSACTION,
		filters=filters,
		fields=["name", "status", "amount", "invoice", "creation"],
		order_by="creation desc",
		limit_page_length=20,
	)
	from retail_store.pos.register import _invoice_payload

	for row in rows:
		if not row.invoice or not frappe.db.exists(SALE, row.invoice):
			continue
		doc = frappe.get_doc(SALE, row.invoice)
		if cint(doc.docstatus) != 0:
			continue
		if pos_profile and doc.get("pos_profile") and doc.pos_profile != pos_profile:
			continue
		if device_id and doc.get("retail_device_id") and doc.retail_device_id != device_id:
			continue
		if doc.owner != frappe.session.user and frappe.session.user != "Administrator":
			continue
		payload = _invoice_payload(doc)
		payload["cart"] = parse_json(doc.get("retail_cart"), None)
		payload["transaction"] = row.name
		payload["card_status"] = row.status
		payload["card_amount"] = row.amount
		payload["timeout_seconds"] = timeout_seconds()
		return payload
	return None
