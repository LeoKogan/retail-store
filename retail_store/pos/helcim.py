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


def chosen_card_mode() -> str | None:
	"""The method in Helcim Settings, also while Helcim is turned off."""
	if not frappe.db.exists("DocType", "Helcim Settings"):
		return None
	return frappe.db.get_single_value("Helcim Settings", "mode_of_payment") or None


def card_off_reason(mode) -> str:
	"""Why the register's Helcim button can't charge a card, and what a manager has to change."""
	if not frappe.db.exists("DocType", "Helcim Settings"):
		return _("No card was charged. The Helcim app isn't installed on this site.")
	if not frappe.db.get_single_value("Helcim Settings", "enabled"):
		return _(
			"No card was charged. Helcim is turned off. Ask a manager to open Helcim Settings, tick Enabled and check the API token."
		)
	chosen = chosen_card_mode()
	if not chosen:
		return _("No card was charged. Ask a manager to choose {0} as the Mode of Payment in Helcim Settings.").format(mode)
	return _(
		"No card was charged. Helcim Settings uses {0}, which can't be used on this register. Ask a manager to choose {1} there, or to add {0} to this register's POS Profile."
	).format(chosen, mode)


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
		order_by="creation desc, name desc",
		limit_page_length=0,
	)


def has_live_card_attempt(invoice_name) -> bool:
	"""A card was charged, or is still pending. Timed Out is not live once it is not approved."""
	return any(row.status in ("Approved", "Pending") for row in _purchases(invoice_name))



def _linked_transactions(invoice_name):
	if not invoice_name or not frappe.db.exists("DocType", TRANSACTION):
		return []
	return frappe.get_all(
		TRANSACTION,
		filters={"invoice": invoice_name, "invoice_doctype": SALE},
		fields=["name", "status", "amount", "transaction_type"],
		order_by="creation desc, name desc",
		limit_page_length=0,
	)


def is_legacy_card_draft(doc) -> bool:
	"""An older draft without the web-register marker, made by a card attempt on this profile."""
	return bool(
		cint(doc.docstatus) == 0
		and not cint(doc.get("retail_web_register"))
		and not cint(doc.get("is_return"))
		and doc.get("pos_profile")
		and _purchases(doc.name)
	)


def _refuse_discard_state(state, legacy=False):
	if state == "Approved":
		frappe.throw(_("A card payment was approved for this sale, so it cannot be discarded."), title=_("Card payment on this sale"))
	if state == "Pending":
		frappe.throw(_("A card payment is still waiting on the reader, so this sale cannot be discarded."), title=_("Card payment open"))
	allowed = ("Timed Out", "Cancelled") if legacy else ("Timed Out", "Cancelled", "Declined")
	if state not in allowed:
		frappe.throw(_("This sale has a card record that is not confirmed as unpaid, so it cannot be discarded."))


def assert_discard_card_attempts(invoice_name, legacy=False) -> None:
	"""A draft may be discarded after a timed-out or cancelled attempt, never if a charge is approved or pending."""
	rows = _linked_transactions(invoice_name)
	for row in rows:
		_refuse_discard_state(row.status, legacy)
		if row.get("transaction_type") not in (None, "Purchase"):
			frappe.throw(_("This sale has a related card refund or reversal, so it cannot be discarded."))
	for row in rows:
		from retail_store.pos.helcim_manual_cancel import _lookup
		try:
			checked = _lookup(row.name)
		except Exception:
			frappe.throw(_("Could not check Helcim, so this sale was not discarded."))
		_refuse_discard_state(checked.get("status"), legacy)


DISCARDED_PREFIX = "Retail register: discarded Sales Invoice "


def detach_discarded_card_attempts(invoice_name, legacy=False) -> None:
	"""Keep each Helcim record as an audit trail while removing the link to the deleted draft."""
	from html import escape
	from frappe.utils import now

	rows = _linked_transactions(invoice_name)
	locked = [frappe.get_doc(TRANSACTION, row.name, for_update=True) for row in rows]
	for txn in locked:
		if txn.status in ("Approved", "Pending"):
			_refuse_discard_state(txn.status, legacy)
		if legacy:
			_refuse_discard_state(txn.status, True)
	for txn in locked:
		note = f"{DISCARDED_PREFIX}{invoice_name}; by {frappe.session.user}; at {now()}"
		values = {"invoice": None}
		if not txn.get("reconciliation_note"):
			values["reconciliation_note"] = f"Discarded Sales Invoice {invoice_name}"
		frappe.db.set_value(TRANSACTION, txn.name, values)
		txn.add_comment("Comment", escape(note))


def flag_discarded_sale_approval(doc, method=None):
	_flag_discarded_sale_approval(doc)
	from retail_store.pos.helcim_close_check import record_approval

	record_approval(doc)


def _flag_discarded_sale_approval(doc):
	"""A late approval for a discarded draft needs a manager; never lose that audit trail."""
	if doc.get("status") != "Approved" or doc.get("invoice") or doc.get("invoice_doctype") != SALE:
		return
	note = frappe.db.get_value(
		"Comment",
		{"reference_doctype": TRANSACTION, "reference_name": doc.name, "content": ["like", DISCARDED_PREFIX + "%"]},
		"content",
	)
	if note:
		doc.orphan_approval = 1
		doc.reconciliation_status = "Needs Review"
		if "Approved – no sale." not in str(doc.get("reconciliation_note") or ""):
			doc.reconciliation_note = note.split("; by ", 1)[0].replace(DISCARDED_PREFIX, "Approved after discarding Sales Invoice ")[:140]


def assert_no_live_card_attempt(invoice_name) -> None:
	if has_live_card_attempt(invoice_name):
		frappe.throw(
			_("A card was charged for this sale, or may still be. Finish the sale, or ask a manager to refund the card first."),
			title=_("Card payment on this sale"),
		)


def assert_no_open_card_attempts(invoice_name, payments=None) -> None:
	"""Before a sale is submitted: nothing is open, and every approved charge is in its payments."""
	from retail_store.pos.helcim_manual_cancel import _lookup, close_attempt

	attempts = list(_purchases(invoice_name))
	attempts = [frappe._dict(row) for row in attempts]
	superseded = []
	for index, row in enumerate(attempts):
		# Newest first. Existing sales may still have older timed-out attempts after a resend.
		if row.status == "Timed Out" and index > 0:
			try:
				checked = _lookup(row.name)
			except Exception:
				frappe.throw(_("Could not check Helcim. The sale was not completed. Try again."))
			state = checked.get("status")
			if state in ("Timed Out", "Cancelled", "Declined"):
				if state == "Timed Out":
					superseded.append((row.name, attempts[index - 1].name))
				row.status = "Cancelled" if state == "Timed Out" else state
			else:
				row.status = state
		if row.status in OPEN_STATUSES or row.status not in (
			"Approved", "Declined", "Cancelled", "Refunded", "Reversed", None
		):
			frappe.throw(
				_("A card payment on this sale is still open. Wait for the terminal, or check the card status."),
				title=_("Card payment open"),
			)
	recorded = {row.get("helcim_transaction") for row in payments or []}
	for row in attempts:
		if payments is not None and row.status == "Approved" and row.name not in recorded:
			frappe.throw(
				_("A card payment of {0} was approved for this sale but isn't in its payments. Choose the card payment again to add it. The card won't be charged twice.").format(
					frappe.format_value(row.amount, {"fieldtype": "Currency"})
				),
				title=_("Card payment missing"),
			)
	for name, newer in superseded:
		close_attempt(name, "Timed Out", superseded_by=newer)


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
	try:
		shift = _need_shift(data.get("pos_profile"))
	except frappe.ValidationError as error:
		from retail_store.pos.opening_status import OutdatedOpeningError

		if not isinstance(error, OutdatedOpeningError) or not data.get("name"):
			raise
		# A previous card charge may already have been approved. Still report it for reconciliation.
		from frappe.utils.messages import clear_last_message

		previous = _previous_attempt(data)
		if previous:
			clear_last_message()
			return previous
		raise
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

	api = _api()
	previous_rows = _purchases(doc.name)
	result = api.start_purchase(doc.name, charge, invoice_doctype=SALE)
	newer = result.get("transaction")
	if newer:
		# _previous_attempt confirmed every earlier attempt was not approved.
		from retail_store.pos.helcim_manual_cancel import close_attempt
		for row in previous_rows:
			if row.name != newer and row.status == "Timed Out":
				close_attempt(row.name, "Timed Out", superseded_by=newer)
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


def _saved_cart(doc) -> dict:
	cart = parse_json(doc.get("retail_cart"), None)
	if cart and cart.get("items"):
		return cart
	return {
		"customer": doc.get("customer"),
		"customer_name": doc.get("customer_name"),
		"remarks": doc.get("remarks") or "",
		"pos_profile": doc.get("pos_profile"),
		"taxes_and_charges": doc.get("taxes_and_charges"),
		"items": [
			{
				"item_code": item.item_code,
				"item_name": item.item_name,
				"qty": item.qty,
				"rate": item.rate,
				"note": item.get("retail_line_note") or "",
				"gift_card": item.get("retail_gift_card"),
			}
			for item in doc.get("items") or []
		],
	}


@frappe.whitelist()
def open_card_attempt(pos_profile=None, device_id=None) -> dict | None:
	"""Restore only this browser's and this cashier's open card-attempt draft."""
	require_till()
	if not pos_profile or not device_id or not frappe.db.exists("DocType", TRANSACTION):
		return None
	from retail_store.pos.access import check_profile
	check_profile(pos_profile)
	filters = {"invoice_doctype": SALE, "transaction_type": "Purchase", "status": ["in", ["Pending", "Timed Out"]]}
	rows = frappe.get_all(
		TRANSACTION,
		filters=filters,
		fields=["name", "status", "amount", "invoice", "creation"],
		order_by="creation desc, name desc",
		limit_page_length=0,
	)
	from retail_store.pos.register import _invoice_payload

	for row in rows:
		if not row.invoice or not frappe.db.exists(SALE, row.invoice):
			continue
		doc = frappe.get_doc(SALE, row.invoice)
		if cint(doc.docstatus) != 0 or doc.get("pos_profile") != pos_profile:
			continue
		if doc.get("retail_device_id") != device_id:
			continue
		if doc.owner != frappe.session.user:
			continue
		payload = _invoice_payload(doc)
		payload["cart"] = _saved_cart(doc)
		payload["device_id"] = doc.get("retail_device_id")
		payload["transaction"] = row.name
		payload["card_status"] = row.status
		payload["card_amount"] = row.amount
		payload["timeout_seconds"] = timeout_seconds()
		return payload
	return None


def recoverable_card_drafts(pos_profile: str, device_id: str | None) -> list:
	"""Card drafts available under Retrieve sale, including older drafts without register markers."""
	if not frappe.db.exists("DocType", TRANSACTION):
		return []
	drafts = frappe.get_all(
		SALE,
		filters={"docstatus": 0, "pos_profile": pos_profile, "is_return": 0},
		fields=["name", "customer", "customer_name", "grand_total", "modified", "owner", "remarks",
			"retail_park_note", "retail_device_id", "retail_web_register"],
		order_by="modified desc",
		limit_page_length=0,
	)
	if not drafts:
		return []
	attempts = frappe.get_all(
		TRANSACTION,
		filters={"invoice": ["in", [d.name for d in drafts]], "invoice_doctype": SALE, "transaction_type": "Purchase"},
		fields=["name", "invoice", "status", "amount"],
		order_by="creation desc, name desc",
		limit_page_length=0,
	)
	latest = {}
	for attempt in attempts:
		latest.setdefault(attempt.invoice, attempt)
	out = []
	for draft in drafts:
		attempt = latest.get(draft.name)
		if not attempt:
			continue
		stored_device = draft.get("retail_device_id")
		legacy = not cint(draft.get("retail_web_register"))
		if not legacy and stored_device and stored_device != device_id:
			continue
		draft["card_draft"] = 1
		draft["card_status"] = attempt.status
		draft["legacy_card_draft"] = int(legacy)
		out.append(draft)
	return out
