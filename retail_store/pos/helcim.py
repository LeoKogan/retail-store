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


CARD_TIMEOUT_SECONDS = 60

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

	doc = _build_invoice(data, draft_name=data.get("name"))
	# A card attempt must not leave an unapproved Helcim payment on the draft.
	doc.payments = [row for row in (doc.payments or []) if "helcim" not in (row.mode_of_payment or "").lower() or row.get("helcim_transaction")]
	doc.save()

	from helcim_integration.api.pos import start_purchase

	result = start_purchase(doc.name, amount, invoice_doctype=doc.doctype) or {}
	result["invoice"] = doc.name
	result["invoice_doctype"] = doc.doctype
	result["waiting"] = result.get("status") == "Pending"
	result["timeout_seconds"] = CARD_TIMEOUT_SECONDS
	return result


@frappe.whitelist()
def poll_card_payment(transaction: str, cart=None) -> dict:
	"""Poll the Helcim attempt. Record the card payment only after approval."""
	from retail_store.pos.access import require_till
	from retail_store.pos.register import _invoice_payload, get_sale_doctype

	require_till()
	from helcim_integration.api.pos import get_status

	status = get_status(transaction) or {}
	state = status.get("status")
	if state == "Pending":
		from frappe.utils import get_datetime, now, time_diff_in_seconds

		txn = frappe.get_doc("Helcim Transaction", transaction, for_update=True)
		if txn.status == "Pending" and txn.transaction_type == "Purchase":
			age = time_diff_in_seconds(now(), get_datetime(txn.creation))
			if age >= CARD_TIMEOUT_SECONDS:
				txn.status = "Timed Out"
				txn.timed_out_at = now()
				txn.error_message = (
					"No result arrived from the reader within 60 seconds. "
					"Recheck before charging again. The reader may still approve this attempt."
				)
				txn.save(ignore_permissions=True)
		state = txn.status
		status = dict(status, status=state)
		if state == "Approved":
			# An approval landed between the poll and the lock.
			from helcim_integration.api.pos import _status_payload
			status = _status_payload(txn)
	invoice = status.get("invoice")
	doctype = status.get("invoice_doctype") or get_sale_doctype()
	if state == "Approved" and invoice:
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
		return payload

	if state in {"Timed Out", "Declined", "Cancelled"} and invoice and frappe.db.exists(doctype, invoice):
		_drop_unapproved_helcim(doctype, invoice)

	messages = {
		"Timed Out": _("Terminal timed out, no charge"),
		"Declined": _("Card declined. Nothing was charged."),
		"Cancelled": _("Card payment cancelled. Nothing was charged."),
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
