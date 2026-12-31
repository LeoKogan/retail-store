"""Closing unpaid card attempts. Helcim cannot clear the card reader: it may show the amount until it times out."""

import re
from html import escape, unescape

import frappe
from frappe import _
from frappe.utils import cint, flt, now

from retail_store.pos.access import require_till
from retail_store.pos.helcim import OPEN_STATUSES, TRANSACTION, _api, _result

MANUAL_PREFIX = "Retail register: Cancelled by cashier"
OLD_MANUAL_PREFIX = "Retail register: Cancelled after checking reader"
READER_NOTICE = "The reader may still show the amount until it times out."
SUPERSEDED_PREFIX = "Retail register: Superseded card attempt"


def _load_transaction(transaction: str):
	txn = frappe.get_doc(TRANSACTION, transaction)
	_api()._assert_can_view_transaction(txn)
	if txn.transaction_type != "Purchase":
		frappe.throw(_("Only a card purchase can be marked cancelled here."))
	return txn


def _lookup(transaction: str, closing: bool = False) -> dict:
	"""Ask Helcim again. Throws when Helcim can't be reached, so nothing is cancelled blindly."""
	from helcim_integration.api.client import HelcimError
	from helcim_integration.api.state import APPROVED, extract_transactions, map_helcim_status, pick_transaction

	api = _api()
	status = dict(api.recheck_transaction(transaction) or {})
	if not status.get("status"):
		frappe.throw(_("Could not check Helcim. The card attempt remains blocked."))
	if status["status"] in (*OPEN_STATUSES, "Cancelled", "Declined"):
		# The recheck stores a connection error without raising it, so make sure Helcim answers.
		txn = frappe.get_doc(TRANSACTION, transaction)
		try:
			client = api.get_client()
			if txn.transaction_id:
				response = client.get_card_transaction(txn.transaction_id)
				remote = response.data if isinstance(response.data, dict) else None
			else:
				response = client.list_card_transactions(invoice_number=txn.invoice_number)
				remote = pick_transaction(
					extract_transactions(response.data), invoice_number=txn.invoice_number, amount=txn.amount
				)
		except HelcimError:
			frappe.throw(
				_("Could not check Helcim. The card attempt remains blocked. Try checking the card status again.")
			)
		if remote:
			status = dict(api.recheck_transaction(transaction) or {})
			if map_helcim_status(remote.get("status")) == APPROVED and status.get("status") != "Approved":
				frappe.throw(
					_("Helcim shows an approval that could not be recorded. Do not charge again; ask a manager to reconcile it.")
				)
	if closing:
		# Closing records the approval for review and never applies a payment.
		return status
	result = _result(transaction, status)
	result["manual_cancel_allowed"] = result.get("status") in OPEN_STATUSES
	if result.get("status") == "Approved":
		result["previous_approved"] = True
		result["message"] = _("Previous card attempt was approved, payment recorded.")
	return result


@frappe.whitelist(methods=["POST"])
def check_unknown_card_payment(transaction: str) -> dict:
	require_till()
	_load_transaction(transaction)
	return _lookup(transaction)


def close_attempt(name, checked_status, superseded_by=None):
	"""Close one attempt after Helcim confirmed there was no approval."""
	txn = frappe.get_doc(TRANSACTION, name, for_update=True)
	if txn.status not in OPEN_STATUSES:
		if txn.status == "Approved":
			frappe.throw(_("A card payment was approved for this sale. Check the card status; do not charge again."))
		return txn
	user = frappe.session.user
	if superseded_by:
		audit = (
			f"{SUPERSEDED_PREFIX}; superseded by {superseded_by}; by {user}; "
			f"Helcim recheck: {checked_status}, no approval; at {now()}"
		)
	else:
		audit = (
			f"{MANUAL_PREFIX}; by {user}; Helcim recheck: {checked_status}, no approval. "
			f"The reader was not cleared by the register. {READER_NOTICE}; at {now()}"
		)
	txn.status = "Cancelled"
	txn.error_message = audit
	txn.rechecked = 1
	txn.save(ignore_permissions=True)
	txn.add_comment("Comment", escape(audit), comment_email=user, comment_by=user)
	return txn


@frappe.whitelist(methods=["POST"])
def mark_card_payment_cancelled(transaction: str, reader_cancelled=0) -> dict:
	"""Close every open attempt on this sale after rechecking Helcim. An approval is recorded, never cancelled.

	Helcim has no API to cancel a terminal request or clear its queue. Cancelling here only closes
	the register records; the reader may keep showing the amount until its timeout.
	"""
	from retail_store.pos.helcim import SALE, _purchases

	require_till()
	original = _load_transaction(transaction)
	result = _lookup(transaction)
	if result.get("status") == "Approved":
		return result

	invoice = original.get("invoice")
	attempts = []
	if invoice and original.get("invoice_doctype") in (None, SALE):
		attempts = _purchases(invoice)
	checked = {transaction: result}
	states = {transaction: result.get("status")}
	for attempt in attempts:
		if attempt.name == transaction:
			continue
		if attempt.status == "Approved":
			return _lookup(attempt.name)
		if attempt.status in OPEN_STATUSES:
			_load_transaction(attempt.name)
			other = _lookup(attempt.name)
			if other.get("status") == "Approved":
				return other
			checked[attempt.name] = other
			states[attempt.name] = other.get("status")

	for name, state in states.items():
		if state not in (*OPEN_STATUSES, "Cancelled", "Declined"):
			frappe.throw(_("A card attempt on this sale is not confirmed as unpaid, so the sale was not cancelled."))

	# Lock and verify all records before writing. An approval arriving meanwhile wins.
	locked = {}
	for name in checked:
		if states[name] in OPEN_STATUSES:
			txn = frappe.get_doc(TRANSACTION, name, for_update=True)
			locked[name] = txn
			if txn.status == "Approved":
				return _lookup(name)

	to_close = [name for name in checked if states[name] in OPEN_STATUSES and locked[name].status in OPEN_STATUSES]
	for name in to_close:
		close_attempt(name, states[name])

	if not to_close:
		if states[transaction] in OPEN_STATUSES:
			return _result(transaction, _api().recheck_transaction(transaction))
		return result
	return {
		"status": "Cancelled",
		"transaction": transaction,
		"invoice": invoice,
		"cancelled_transactions": to_close,
		"manual_cancel": True,
		"message": _("Card payment cancelled. No charge.") + " " + _(READER_NOTICE),
	}


def manual_cancellations(transactions: list) -> list[dict]:
	by_name = {t.get("name"): t for t in transactions}
	if not by_name:
		return []
	comments = frappe.get_all(
		"Comment",
		filters={
			"reference_doctype": "Helcim Transaction",
			"reference_name": ["in", list(by_name)],
		},
		or_filters=[
			["content", "like", "%" + MANUAL_PREFIX + "%"],
			["content", "like", "%" + OLD_MANUAL_PREFIX + "%"],
		],
		fields=["reference_name", "content", "comment_by", "creation"],
		order_by="creation asc",
		limit_page_length=0,
	)
	out = []
	for c in comments:
		t = by_name[c.reference_name]
		content = unescape(re.sub(r"<[^>]*>", "", c.get("content") or ""))
		timestamp = content.rsplit("; at ", 1)[1] if "; at " in content else str(c.get("creation") or "")
		match = re.search(r"; (Helcim recheck: .*); at ", content)
		note = (
			"Cancelled by cashier. " + match.group(1)
			if match
			else "Cancelled by cashier. The reader may still have shown the amount until it timed out."
		)
		out.append({
			"transaction": c.reference_name,
			"invoice": t.get("invoice") or "",
			"amount": flt(t.get("amount"), 2),
			"status": t.get("status"),
			"note": note,
			"user": c.get("comment_by") or "",
			"time": timestamp,
		})
	return out
