"""Card / Helcim hook for the web register.

The business is moving card payments from Clover to Helcim. Card processing
lives in the separate LeoKogan/helcim_integration app. This module only
records the tender and, when that app is installed, calls its hook.

helcim_integration can implement either:

* a hook ``retail_store_card_payment`` in its hooks.py, or
* a whitelisted method ``helcim_integration.pos.charge``.

The hook / method receives a dict and should return
``{"ok": True, "reference": "..."}`` or throw. If neither is present the
cashier confirms the terminal approved the amount and the Mode of Payment
is recorded as-is.
"""

from __future__ import annotations

import frappe
from frappe import _


DEFAULT_CARD_TIMEOUT_SECONDS = 30
CARD_GRACE_SECONDS = 3

CARD_MODE_HINTS = ("helcim", "clover", "card", "credit card", "debit")


def is_card_mode(mode_of_payment: str | None, mode_type: str | None = None) -> bool:
	name = (mode_of_payment or "").lower()
	if any(hint in name for hint in CARD_MODE_HINTS):
		return True
	return (mode_type or "") == "Bank" and "ecom" not in name and "gift" not in name


def charge_card(payload: dict) -> dict:
	"""Ask helcim_integration to charge, or fall back to a manual card tender."""
	hooks = frappe.get_hooks("retail_store_card_payment") or []
	for path in hooks:
		result = frappe.get_attr(path)(payload) or {}
		if result.get("ok") is False:
			frappe.throw(result.get("message") or _("The card payment was declined."))
		return {"processed": True, "reference": result.get("reference"), "provider": path}

	if frappe.db.exists("Module Def", "Helcim Integration") or "helcim_integration" in frappe.get_installed_apps():
		method = "helcim_integration.pos.charge"
		try:
			result = frappe.get_attr(method)(payload) or {}
		except Exception:
			# The app is installed but this version has no POS charge helper yet.
			result = None
		if result is not None:
			if result.get("ok") is False:
				frappe.throw(result.get("message") or _("The card payment was declined."))
			return {"processed": True, "reference": result.get("reference"), "provider": method}

	return {
		"processed": False,
		"reference": payload.get("reference"),
		"provider": None,
		"message": _("Card processing is not connected. Confirm the terminal approved the amount."),
	}


def _positive_seconds(value) -> int:
	try:
		seconds = int(float(value or 0))
	except (TypeError, ValueError, OverflowError):
		return 0
	return seconds if seconds > 0 else 0


def get_card_timeout_seconds(invoice: str | None = None, invoice_doctype: str | None = None, pos_profile: str | None = None) -> int:
	"""Read the terminal wait from Helcim's POS context, then its settings."""
	if "helcim_integration" not in frappe.get_installed_apps():
		return DEFAULT_CARD_TIMEOUT_SECONDS
	try:
		from helcim_integration.api import pos

		context_fn = getattr(pos, "get_pos_context", None)
		if callable(context_fn):
			if not invoice and pos_profile:
				from retail_store.pos.invoice_mode import get_sale_doctype

				invoice_doctype = get_sale_doctype()
				rows = frappe.get_all(
					invoice_doctype,
					filters={"pos_profile": pos_profile, "is_pos": 1},
					pluck="name",
					order_by="creation desc",
					limit_page_length=1,
				)
				invoice = rows[0] if rows else None
			if invoice:
				messages = getattr(frappe.local, "message_log", None)
				before = len(messages) if isinstance(messages, list) else None
				try:
					context = context_fn(invoice, invoice_doctype=invoice_doctype or "POS Invoice") or {}
					seconds = _positive_seconds(context.get("timeout_seconds"))
					if seconds:
						# Versions before the integration update turn an empty setting into 120.
						if not _positive_seconds(frappe.db.get_single_value("Helcim Settings", "timeout_seconds")):
							return DEFAULT_CARD_TIMEOUT_SECONDS
						return seconds
				except Exception:
					# Context lookup is optional for boot; the shared setting remains available.
					if before is not None:
						del messages[before:]
	except ImportError:
		pass

	if not frappe.db.exists("DocType", "Helcim Settings"):
		return DEFAULT_CARD_TIMEOUT_SECONDS
	value = frappe.db.get_single_value("Helcim Settings", "timeout_seconds")
	return _positive_seconds(value) or DEFAULT_CARD_TIMEOUT_SECONDS


def _transaction_age(txn) -> float:
	from frappe.utils import get_datetime, now, time_diff_in_seconds

	return time_diff_in_seconds(now(), get_datetime(txn.creation))


def _mark_timed_out(transaction: str, timeout: int, *, enforce_age: bool = True) -> str:
	from frappe.utils import now

	txn = frappe.get_doc("Helcim Transaction", transaction, for_update=True)
	if txn.status == "Pending" and txn.transaction_type == "Purchase":
		if not enforce_age or _transaction_age(txn) >= timeout + CARD_GRACE_SECONDS:
			txn.status = "Timed Out"
			txn.timed_out_at = now()
			txn.error_message = (
				f"No result arrived from the reader within {timeout} seconds. "
				"Recheck before charging again. The reader may still approve this attempt."
			)
			txn.save(ignore_permissions=True)
	return txn.status


UNKNOWN_CARD_MESSAGE = "Status unknown – check the reader before retrying"


def _recheck_before_retry(transaction: str) -> dict:
	"""Use Helcim's required recheck before another attempt on the same sale."""
	from helcim_integration.api.pos import recheck_transaction

	status = dict(recheck_transaction(transaction) or {})
	if not status or not status.get("status"):
		frappe.throw(_(UNKNOWN_CARD_MESSAGE))
	return status


def _previous_attempt(data: dict) -> dict | None:
	"""Resolve earlier attempts before rebuilding (and possibly clearing) the draft."""
	from retail_store.pos.access import check_profile
	from retail_store.pos.register import _load_sale

	if not data.get("name"):
		return None
	doc = _load_sale(data["name"])
	if int(doc.docstatus or 0) != 0:
		frappe.throw(_("Sale {0} is no longer a draft.").format(doc.name))
	if doc.pos_profile:
		check_profile(doc.pos_profile)
	if doc.pos_profile and data.get("pos_profile") and doc.pos_profile != data.get("pos_profile"):
		frappe.throw(_("This sale belongs to another register."))
	frappe.db.get_value(doc.doctype, doc.name, "name", for_update=True)
	attempts = frappe.get_all(
		"Helcim Transaction",
		filters={"invoice": doc.name, "invoice_doctype": doc.doctype, "transaction_type": "Purchase"},
		fields=["name", "status"],
		order_by="creation desc",
		limit_page_length=0,
	)
	timeout = get_card_timeout_seconds(doc.name, doc.doctype)
	for attempt in attempts:
		status = _recheck_before_retry(attempt.name)
		state = status.get("status")
		if state == "Approved":
			result = _record_result(attempt.name, status)
			result["previous_approved"] = True
			result["message"] = _("Previous card attempt was approved, payment recorded.")
			return result
		if state not in {"Declined", "Cancelled"}:
			# Only a definitive result from Helcim releases this sale for another charge.
			return {
				"status": "Unknown",
				"transaction": attempt.name,
				"invoice": doc.name,
				"invoice_doctype": doc.doctype,
				"waiting": False,
				"retry_blocked": True,
				"message": _(UNKNOWN_CARD_MESSAGE),
			}
	return None


def assert_card_attempts_settled(data: dict, doc) -> None:
	"""Do not submit a sale with an unresolved or missing Helcim payment."""
	name = data.get("name")
	if not name or not frappe.db.exists("DocType", "Helcim Transaction"):
		return
	attempts = frappe.get_all(
		"Helcim Transaction",
		filters={"invoice": name, "invoice_doctype": doc.doctype, "transaction_type": "Purchase"},
		fields=["name", "status"],
		limit_page_length=0,
	)
	for attempt in attempts:
		status = attempt.status
		if status not in {"Approved", "Declined", "Cancelled", "Refunded", "Reversed"}:
			status = (_recheck_before_retry(attempt.name) or {}).get("status")
		if status in {"Refunded", "Reversed", "Declined", "Cancelled"}:
			continue
		if status == "Approved":
			txn = frappe.get_doc("Helcim Transaction", attempt.name)
			from helcim_integration.api.pos import _payment_already_applied

			if not _payment_already_applied(doc, txn):
				frappe.throw(_("A card payment was approved for this sale. Use Helcim Card to record it before submitting."))
			continue
		frappe.throw(_(UNKNOWN_CARD_MESSAGE))


@frappe.whitelist(methods=["POST"])
def start_card_payment(cart=None, amount=None) -> dict:
	"""Save the cart as a draft and send the amount to the Helcim reader.

	Uses the same terminal purchase API as the desk POS:
	helcim_integration.api.pos.start_purchase. Does not record a payment row.
	"""
	from retail_store.pos.access import require_till
	from retail_store.pos.register import (
		_build_invoice,
		parse_json,
		require_open_register,
	)
	from frappe.utils import flt

	require_till()
	data = parse_json(cart, {}) or {}
	require_open_register(data.get("pos_profile"), data)
	amount = flt(amount, 2)
	if amount <= 0:
		frappe.throw(_("Enter an amount to charge on the card terminal."))
	if "helcim_integration" not in frappe.get_installed_apps():
		frappe.throw(_("Helcim is not installed on this site."))

	previous = _previous_attempt(data)
	if previous is not None:
		return previous

	doc = _build_invoice(data, draft_name=data.get("name"))
	from retail_store.pos.line_pricing import require_item_prices

	require_item_prices(doc)
	# Preserve approvals saved on the draft even if the browser cart is stale.
	existing_approved = []
	if not doc.is_new():
		saved = frappe.get_doc(doc.doctype, doc.name)
		for row in saved.payments or []:
			link = row.get("helcim_transaction")
			if link and frappe.db.get_value("Helcim Transaction", link, "status") == "Approved":
				existing_approved.append(row)
	doc.payments = [row for row in (doc.payments or []) if "helcim" not in (row.mode_of_payment or "").lower() or row.get("helcim_transaction")]
	for row in existing_approved:
		link = row.get("helcim_transaction")
		status = {"status": "Approved", "invoice": doc.name, "invoice_doctype": doc.doctype, "transaction": link}
		result = _record_result(link, status)
		result["previous_approved"] = True
		result["message"] = _("Previous card attempt was approved, payment recorded.")
		return result
	doc.save()

	from helcim_integration.api.pos import start_purchase

	result = dict(start_purchase(doc.name, amount, invoice_doctype=doc.doctype) or {})
	result["invoice"] = doc.name
	result["invoice_doctype"] = doc.doctype
	result["waiting"] = result.get("status") == "Pending"
	result["timeout_seconds"] = get_card_timeout_seconds(doc.name, doc.doctype)
	return result


def _timeout_for_status(status: dict) -> int:
	return get_card_timeout_seconds(status.get("invoice"), status.get("invoice_doctype"))


@frappe.whitelist()
def poll_card_payment(transaction: str, cart=None, final=0) -> dict:
	"""Poll the Helcim attempt. Record the card payment only after approval."""
	from retail_store.pos.access import require_till
	from frappe.utils import cint

	require_till()
	from helcim_integration.api.pos import get_status, recheck_transaction

	# get_status reads the status stored by the terminalCancel webhook and asks
	# Helcim about pending or timed-out attempts.
	status = dict(get_status(transaction) or {})
	state = status.get("status")
	timeout = _timeout_for_status(status)
	if cint(final) and state in {"Cancelled", "Timed Out"}:
		status = dict(recheck_transaction(transaction) or {})
		state = status.get("status")
	if state == "Pending":
		txn = frappe.get_doc("Helcim Transaction", transaction)
		if txn.status == "Pending" and txn.transaction_type == "Purchase":
			if _transaction_age(txn) >= timeout + CARD_GRACE_SECONDS:
				_mark_timed_out(transaction, timeout)
		state = frappe.db.get_value("Helcim Transaction", transaction, "status")
		if state == "Approved":
			status = _approved_status(transaction)
		else:
			status = dict(status, status=state)
	status = _record_result(transaction, status)
	status["timeout_seconds"] = timeout
	return status


@frappe.whitelist(methods=["POST"])
def end_card_wait(transaction: str, reason: str = "timeout") -> dict:
	"""Check the result after the cashier stops waiting. Only the reader can cancel."""
	from retail_store.pos.access import require_till

	require_till()
	from helcim_integration.api import pos

	# recheck_transaction performs the permission check and a forced lookup.
	status = dict(pos.recheck_transaction(transaction) or {})
	timeout = _timeout_for_status(status)
	if status.get("status") == "Pending":
		if reason != "cancel":
			_mark_timed_out(transaction, timeout)
		state = frappe.db.get_value("Helcim Transaction", transaction, "status")
		status = dict(status, status=state)
		if state == "Approved":
			status = _approved_status(transaction)
	result = _record_result(transaction, status)
	result["timeout_seconds"] = timeout
	return result


def _approved_status(transaction: str) -> dict:
	from helcim_integration.api.pos import _status_payload

	return _status_payload(frappe.get_doc("Helcim Transaction", transaction))


def _record_result(transaction: str, status: dict) -> dict:
	from retail_store.pos.register import _invoice_payload, get_sale_doctype

	status = dict(status)
	state = status.get("status")
	invoice = status.get("invoice")
	doctype = status.get("invoice_doctype") or get_sale_doctype()
	if state == "Approved" and invoice:
		frappe.db.get_value(doctype, invoice, "name", for_update=True)
		doc = frappe.get_doc(doctype, invoice)
		txn = frappe.get_doc("Helcim Transaction", transaction)
		from helcim_integration.api.pos import _apply_payment_row, _payment_already_applied

		if not _payment_already_applied(doc, txn):
			if int(doc.docstatus or 0) != 0 or txn.get("orphan_approval"):
				frappe.throw(_("The card was approved but the payment could not be recorded. Do not charge again; ask a manager to reconcile it."))
			_apply_payment_row(doc, txn)
			doc = frappe.get_doc(doctype, invoice)
		payload = _invoice_payload(doc)
		payload["payments"] = [
			{
				"mode_of_payment": p.mode_of_payment,
				"amount": p.amount,
				"gift_card": p.get("gift_card"),
				"reference_no": p.get("reference_no"),
				"helcim_transaction": p.get("helcim_transaction"),
			}
			for p in (doc.payments or [])
			if flt_amount(p.amount)
		]
		paid = sum(float(p["amount"] or 0) for p in payload["payments"])
		payload["settled"] = round(float(payload.get("grand_total") or 0) - paid, 2) <= 0.009
		payload["status"] = state
		payload["transaction"] = transaction
		payload["invoice"] = invoice
		payload["invoice_doctype"] = doctype
		return payload

	if state in {"Timed Out", "Declined", "Cancelled"} and invoice and frappe.db.exists(doctype, invoice):
		_drop_unapproved_helcim(doctype, invoice)

	messages = {
		"Timed Out": _(UNKNOWN_CARD_MESSAGE),
		"Declined": _("Card declined. No charge."),
		"Cancelled": _("Card payment cancelled. No charge."),
	}
	status["message"] = messages.get(state, status.get("message") or "Waiting for card on terminal...")
	status["settled"] = False
	return status


def flt_amount(value) -> bool:
	from frappe.utils import flt
	return bool(flt(value))


def _drop_unapproved_helcim(doctype: str, invoice: str) -> None:
	doc = frappe.get_doc(doctype, invoice)
	if int(doc.docstatus or 0) != 0:
		return
	kept = []
	changed = False
	for pay in doc.payments or []:
		if "helcim" in (pay.mode_of_payment or "").lower() and not pay.get("helcim_transaction"):
			changed = True
			continue
		if "helcim" in (pay.mode_of_payment or "").lower() and pay.get("helcim_transaction"):
			st = frappe.db.get_value("Helcim Transaction", pay.get("helcim_transaction"), "status")
			if st != "Approved":
				changed = True
				continue
		kept.append(pay)
	if not changed:
		return
	doc.payments = []
	for pay in kept:
		doc.append("payments", pay.as_dict())
	doc.save()
