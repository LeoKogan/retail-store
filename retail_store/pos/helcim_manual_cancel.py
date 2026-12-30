"""Manager-approved resolution of a card attempt with an unknown result."""

import frappe
from frappe import _


MANUAL_PREFIX = "Retail register: Cancelled after checking reader"
READER_CONFIRMATION = "I pressed Cancel on the card reader and it is back to idle."
MANAGER_ROLES = {"Store Manager", "Sales Store Manager", "Sales Manager"}


def is_card_manager(user: str) -> bool:
	return bool(user and set(frappe.get_roles(user)).intersection(MANAGER_ROLES))


def _lookup(transaction: str) -> dict:
	from helcim_integration.api import pos
	from helcim_integration.api.client import HelcimError
	from helcim_integration.api.state import extract_transactions, pick_transaction
	from retail_store.pos.helcim import _record_result

	status = dict(pos.recheck_transaction(transaction) or {})
	if not status.get("status"):
		frappe.throw(_("Could not check Helcim. The card attempt remains blocked."))
	if status["status"] in {"Pending", "Timed Out"}:
		# The integration records lookup errors without raising them.
		# Confirm Helcim was reachable before offering a manual cancellation.
		txn = frappe.get_doc("Helcim Transaction", transaction)
		try:
			client = pos.get_client()
			if txn.transaction_id:
				response = client.get_card_transaction(txn.transaction_id)
				remote = response.data if isinstance(response.data, dict) else None
			else:
				response = client.list_card_transactions(invoice_number=txn.invoice_number)
				remote = pick_transaction(
					extract_transactions(response.data),
					invoice_number=txn.invoice_number,
					amount=txn.amount,
				)
		except HelcimError:
			frappe.throw(_("Could not check Helcim. The card attempt remains blocked. Try checking the card status again."))
		if remote:
			status = dict(pos.recheck_transaction(transaction) or {})
			from helcim_integration.api.state import APPROVED, map_helcim_status

			if map_helcim_status(remote.get("status")) == APPROVED and status.get("status") != "Approved":
				frappe.throw(_("Helcim shows an approval that could not be recorded. Do not charge again; ask a manager to reconcile it."))
	result = _record_result(transaction, status)
	state = result.get("status")
	result["manual_cancel_allowed"] = state in {"Pending", "Timed Out"}
	result["is_card_manager"] = is_card_manager(frappe.session.user)
	if state == "Approved":
		result["previous_approved"] = True
		result["message"] = _("Previous card attempt was approved, payment recorded.")
	return result


@frappe.whitelist(methods=["POST"])
def check_unknown_card_payment(transaction: str) -> dict:
	from retail_store.pos.access import require_till

	require_till()
	_load_transaction(transaction)
	return _lookup(transaction)


def _load_transaction(transaction: str):
	from helcim_integration.api.pos import _assert_can_view_transaction

	txn = frappe.get_doc("Helcim Transaction", transaction)
	_assert_can_view_transaction(txn)
	if txn.transaction_type != "Purchase":
		frappe.throw(_("Only a card purchase can be marked cancelled here."))
	return txn


def _manager_approval(manager_user: str | None, manager_password: str | None) -> str | None:
	from frappe.utils.password import check_password

	if not manager_user or not manager_password:
		return None
	name = str(manager_user).strip()
	user = frappe.db.get_value("User", name, "name") or frappe.db.get_value("User", {"username": name}, "name")
	if not user or not frappe.db.get_value("User", user, "enabled"):
		return None
	try:
		verified = check_password(user, manager_password, delete_tracker_cache=False)
	except frappe.AuthenticationError:
		return None
	return verified if is_card_manager(verified) else None


@frappe.whitelist(methods=["POST"])
def mark_card_payment_cancelled(transaction: str, manager_user: str | None = None, manager_password: str | None = None, reader_cancelled=False) -> dict:
	from retail_store.pos.access import require_till
	from frappe.utils import now
	from retail_store.pos.helcim import _record_result

	require_till()
	txn = _load_transaction(transaction)
	form = getattr(frappe.local, "form_dict", None)
	if isinstance(form, dict):
		form.pop("manager_password", None)
	current = frappe.session.user
	if not (reader_cancelled is True or reader_cancelled == 1 or reader_cancelled == "1"):
		frappe.throw(_("Confirm that you pressed Cancel on the card reader and that it is back to idle."))
	approver = current if is_card_manager(current) else None
	if not approver:
		if not manager_user or not manager_password:
			return {
				"status": txn.status,
				"requires_manager_approval": True,
				"message": _("A manager must approve marking this card attempt cancelled."),
			}
		cache = frappe.cache
		key = "retail-card-cancel-approval:" + current
		failures = int(cache.get_value(key, expires=True, use_local_cache=False) or 0)
		if failures >= 5:
			return {
				"status": txn.status,
				"requires_manager_approval": True,
				"message": _("Too many failed manager approvals. Try again in 10 minutes."),
			}
		approver = _manager_approval(manager_user, manager_password)
		if not approver:
			cache.set_value(key, failures + 1, expires_in_sec=600)
			return {
				"status": txn.status,
				"requires_manager_approval": True,
				"message": _("Manager approval failed. Check the manager's username, password, and role."),
			}
		cache.delete_value(key)

	# Final lookup after the reader confirmation, immediately before saving.
	result = _lookup(transaction)
	if result.get("status") not in {"Pending", "Timed Out"}:
		return result

	if txn.invoice_doctype and txn.invoice:
		frappe.db.get_value(txn.invoice_doctype, txn.invoice, "name", for_update=True)
	txn = frappe.get_doc("Helcim Transaction", transaction, for_update=True)
	if txn.status not in {"Pending", "Timed Out"}:
		from retail_store.pos.helcim import _approved_status

		return _record_result(transaction, _approved_status(transaction))

	timestamp = now()
	audit = (
		f"{MANUAL_PREFIX}; approved by {approver}; requested by {current}; "
		f"confirmed: {READER_CONFIRMATION}; at {timestamp}"
	)
	txn.status = "Cancelled"
	txn.error_message = audit
	txn.rechecked = 1
	txn.save(ignore_permissions=True)
	from html import escape

	txn.add_comment("Comment", escape(audit), comment_email=approver, comment_by=approver)

	invoice = txn.invoice
	doctype = txn.invoice_doctype
	if invoice and doctype:
		from retail_store.pos.helcim import _drop_unapproved_helcim

		_drop_unapproved_helcim(doctype, invoice)
	return {
		"status": "Cancelled",
		"transaction": transaction,
		"invoice": invoice,
		"invoice_doctype": doctype,
		"manual_cancel": True,
		"message": _("Card payment cancelled. No charge."),
	}


def manual_cancellations(transactions: list) -> list[dict]:
	from html import unescape
	from frappe.utils import flt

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
		import re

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
