"""Closing a card attempt whose result is unknown, once the cashier has checked the reader."""

import re
from html import escape, unescape

import frappe
from frappe import _
from frappe.utils import cint, flt, now

from retail_store.pos.access import require_till
from retail_store.pos.helcim import OPEN_STATUSES, TRANSACTION, _api, _result

MANUAL_PREFIX = "Retail register: Cancelled after checking reader"
READER_CONFIRMATION = "I pressed Cancel on the card reader and it is back to idle."


def _load_transaction(transaction: str):
	txn = frappe.get_doc(TRANSACTION, transaction)
	_api()._assert_can_view_transaction(txn)
	if txn.transaction_type != "Purchase":
		frappe.throw(_("Only a card purchase can be marked cancelled here."))
	return txn


def _lookup(transaction: str) -> dict:
	"""Ask Helcim again. Throws when Helcim can't be reached, so nothing is cancelled blindly."""
	from helcim_integration.api.client import HelcimError
	from helcim_integration.api.state import APPROVED, extract_transactions, map_helcim_status, pick_transaction

	api = _api()
	status = dict(api.recheck_transaction(transaction) or {})
	if not status.get("status"):
		frappe.throw(_("Could not check Helcim. The card attempt remains blocked."))
	if status["status"] in OPEN_STATUSES:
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


@frappe.whitelist(methods=["POST"])
def mark_card_payment_cancelled(transaction: str, reader_cancelled=0) -> dict:
	"""Close an unknown attempt. Helcim is asked one last time: an approval is recorded, never cancelled."""
	require_till()
	_load_transaction(transaction)
	if not cint(reader_cancelled):
		frappe.throw(_("Confirm that you pressed Cancel on the card reader and that it is back to idle."))
	result = _lookup(transaction)
	if result.get("status") not in OPEN_STATUSES:
		return result

	txn = frappe.get_doc(TRANSACTION, transaction, for_update=True)
	if txn.status not in OPEN_STATUSES:
		return _result(transaction, _api().recheck_transaction(transaction))
	user = frappe.session.user
	audit = f"{MANUAL_PREFIX}; by {user}; confirmed: {READER_CONFIRMATION}; at {now()}"
	txn.status = "Cancelled"
	txn.error_message = audit
	txn.rechecked = 1
	txn.save(ignore_permissions=True)
	txn.add_comment("Comment", escape(audit), comment_email=user, comment_by=user)
	return {
		"status": "Cancelled",
		"transaction": transaction,
		"invoice": txn.invoice,
		"manual_cancel": True,
		"message": _("Card payment cancelled. No charge."),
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
			"content": ["like", "%" + MANUAL_PREFIX + "%"],
		},
		fields=["reference_name", "content", "comment_by", "creation"],
		order_by="creation asc",
		limit_page_length=0,
	)
	out = []
	for c in comments:
		t = by_name[c.reference_name]
		content = unescape(re.sub(r"<[^>]*>", "", c.get("content") or ""))
		timestamp = content.rsplit("; at ", 1)[1] if "; at " in content else str(c.get("creation") or "")
		out.append({
			"transaction": c.reference_name,
			"invoice": t.get("invoice") or "",
			"amount": flt(t.get("amount"), 2),
			"status": t.get("status"),
			"note": (
				"Cancelled after checking reader. " + READER_CONFIRMATION
				if "; confirmed: " + READER_CONFIRMATION + "; at " in content
				else "Cancelled after checking reader"
			),
			"user": c.get("comment_by") or "",
			"time": timestamp,
		})
	return out
