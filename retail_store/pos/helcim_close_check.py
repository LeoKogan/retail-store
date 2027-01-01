"""Live Helcim checks when a register is previewed for closing or is closed.

The integration keeps its existing transaction statuses so refunds and payment
guards continue to work. Close displays flagged approvals as "Approved – no sale".
Audit events use protected comments, so no schema migration is needed.
"""

from __future__ import annotations

import json
import threading
import uuid
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import timedelta
from functools import wraps
from html import escape
from zoneinfo import ZoneInfo

import frappe
from frappe import _
from frappe.utils import cint, flt, get_datetime, get_system_timezone, now, now_datetime

LATE_WARNING = "Card approved by Helcim after cancel. No sale recorded. Refund or attach to a sale."
REMOTE_WARNING = "Card approved by Helcim but no matching local record. Refund or attach to a sale."
OFFLINE_WARNING = "The card check couldn't run because Helcim could not be checked. A Store Manager must acknowledge this before closing."
PREFIX = "retail-close-card:"
TRANSACTION = "Helcim Transaction"
FINAL_OPEN = ("Cancelled", "Timed Out", "Declined")
SUCCESS = ("Approved", "Refunded", "Reversed")

_active = ContextVar("retail_close_card_check", default=None)
_writing = ContextVar("retail_close_card_audit", default=False)
_lock = threading.RLock()
_users = 0
_patched = []


def is_manager() -> bool:
	user = frappe.session.user
	return user != "Guest" and (user == "Administrator" or "Store Manager" in (frappe.get_roles(user) or []))


def _events(opening) -> list[dict]:
	rows = frappe.get_all(
		"Comment",
		filters={
			"reference_doctype": "POS Opening Entry",
			"reference_name": opening.name,
			"subject": ["like", PREFIX + "%"],
		},
		fields=["subject"],
		order_by="creation asc",
		limit_page_length=0,
	)
	events = [json.loads(row.get("subject")[len(PREFIX):]) for row in rows]
	return sorted(events, key=lambda e: e.get("seq", 0))


def _write(opening, event: dict, message: str):
	events = _events(opening)
	event = {**event, "seq": len(events) + 1, "at": str(now())}
	token = _writing.set(True)
	try:
		frappe.get_doc({
			"doctype": "Comment",
			"comment_type": "Info",
			"reference_doctype": "POS Opening Entry",
			"reference_name": opening.name,
			"subject": PREFIX + json.dumps(event, ensure_ascii=False),
			"content": escape(message),
		}).insert(ignore_permissions=True)
	finally:
		_writing.reset(token)
	return event


def protect_audit(doc, method=None):
	"""Only the close check and the manager acknowledgement may write these records."""
	if _writing.get():
		return
	subjects = [str(doc.get("subject") or "")]
	if doc.get("name") and (method == "on_trash" or not doc.is_new()):
		subjects.append(str(frappe.db.get_value("Comment", doc.name, "subject") or ""))
	if any(s.startswith(PREFIX) for s in subjects):
		frappe.throw(_("Card closing records can only be changed from Register Close."), frappe.PermissionError)


def needs_recheck(t) -> bool:
	status = t.get("status")
	return status == "Pending" or (status in FINAL_OPEN and not t.get("transaction_id"))


def _explicit(t, p) -> bool:
	link = str(p.get("helcim_transaction") or "")
	ref = str(p.get("reference_no") or "")
	if link:
		return link == str(t.get("name") or "")
	return bool(ref and ref in ({str(t.get("name") or ""), str(t.get("transaction_id") or "")} - {""}))


def _same_amount(t, p) -> bool:
	from retail_store.pos.helcim_reconciliation import _signed

	return round(_signed(t) * 100) == round(flt(p.get("amount"), 2) * 100)


def _attached_elsewhere(t) -> bool:
	"""A manager may attach the charge to a submitted sale, including one in another shift."""
	or_filters = []
	for doctype in ("Sales Invoice", "POS Invoice"):
		payment_doctype = doctype + " Payment"
		if doctype == "POS Invoice" and not frappe.db.exists("DocType", doctype):
			continue
		or_filters = []
		if t.get("name") and frappe.get_meta(payment_doctype).has_field("helcim_transaction"):
			or_filters.append(["helcim_transaction", "=", t.get("name")])
		if t.get("transaction_id"):
			refs = [str(t.get("transaction_id"))]
			if t.get("name"):
				refs.append(str(t.get("name")))
			or_filters.append(["reference_no", "in", refs])
		if not or_filters:
			continue
		fields = ["parent", "parenttype", "amount", "reference_no"]
		if frappe.get_meta(payment_doctype).has_field("helcim_transaction"):
			fields.append("helcim_transaction")
		rows = frappe.get_all(
			payment_doctype,
			filters={"parenttype": doctype},
			or_filters=or_filters,
			fields=fields,
			limit_page_length=0,
		)
		for p in rows:
			if _explicit(t, p) and _same_amount(t, p):
				if cint(frappe.db.get_value(doctype, p.get("parent"), "docstatus")) == 1:
					return True
	return False


def _initial_sale(t, payments) -> bool:
	for p in payments:
		if _same_amount(t, p) and (
			_explicit(t, p)
			or (
				not p.get("helcim_transaction")
				and not p.get("reference_no")
				and t.get("invoice")
				and p.get("parent") == t.get("invoice")
				and p.get("parenttype") == t.get("invoice_doctype")
			)
		):
			return True
	return False


def _warning(previous, kind) -> str:
	if kind in ("Refund", "Reverse"):
		return "Card refund approved by Helcim. No matching register refund recorded. Check and attach it to the return."
	return LATE_WARNING


def record_approval(doc):
	"""Write the flag before Helcim's recheck commits the approved transaction."""
	ctx = _active.get()
	if not ctx or doc.get("name") != ctx["name"]:
		return
	original = ctx["original"]
	status = doc.get("status")
	if status not in SUCCESS:
		return
	# Preserve the invoice link, including the deliberately empty link of a discarded draft.
	doc.invoice = original.get("invoice")
	doc.invoice_doctype = original.get("invoice_doctype")
	if _initial_sale(doc, ctx["payments"]) or _attached_elsewhere(doc):
		return
	key = "local:" + doc.name
	warning = _warning(original.get("status"), doc.get("transaction_type"))
	existing = _events(ctx["opening"])
	if not any(e.get("event") == "issue" and e.get("key") == key for e in existing):
		previous = str(doc.get("reconciliation_note") or "")
		note = f"Approved – no sale. Previous status: {original.get('status')}. {warning}"
		if warning not in previous:
			doc.reconciliation_note = (previous + "\n" + note).strip() if previous else note
		doc.reconciliation_status = "Needs Review"
		doc.error_message = warning
		if (doc.get("transaction_type") or "Purchase") == "Purchase":
			doc.orphan_approval = 1
			if original.get("status") in FINAL_OPEN:
				doc.late_approval = 1
		_write(ctx["opening"], {
			"event": "issue",
			"key": key,
			"kind": "late",
			"transaction": doc.name,
			"transaction_id": str(doc.get("transaction_id") or ""),
			"invoice": original.get("invoice") or "",
			"previous_status": original.get("status"),
			"warning": warning,
		}, warning + " " + doc.name)


@contextmanager
def closing_lookup(opening, txn, payments):
	"""Reuse the manual recheck while preventing any automatic payment writes."""
	global _users
	from retail_store.pos.helcim import _api

	api = _api()
	names = ("_decision_for_payload", "_apply_payment_row", "_apply_refund_row", "_assert_can_view_transaction")
	for name in names:
		if not callable(getattr(api, name, None)):
			raise RuntimeError("The installed Helcim integration cannot recheck cards without creating payments.")
	ctx = {
		"opening": opening,
		"name": txn.name,
		"original": {k: txn.get(k) for k in ("name", "status", "invoice", "invoice_doctype", "transaction_type")},
		"payments": payments,
	}

	def wrap(name, original):
		@wraps(original)
		def wrapper(*args, **kwargs):
			current = _active.get()
			if not current:
				return original(*args, **kwargs)
			if name == "_assert_can_view_transaction":
				doc = args[0] if args else kwargs.get("doc")
				if doc is not None and doc.get("name") == current["name"]:
					# The caller has already authorized access to this register session.
					# Discarded drafts have no invoice, which the normal recheck refuses.
					if current.get("authorized"):
						return None
				return original(*args, **kwargs)
			doc = args[1] if name in ("_apply_payment_row", "_apply_refund_row") and len(args) > 1 else (
				args[0] if args else kwargs.get("doc")
			)
			if doc is None or doc.get("name") != current["name"]:
				return original(*args, **kwargs)
			if name == "_decision_for_payload":
				decision = original(*args, **kwargs)
				decision.apply_payment = False
				if decision.new_status == "Approved" and not (
					_initial_sale(doc, current["payments"]) or _attached_elsewhere(doc)
				):
					if (doc.get("transaction_type") or "Purchase") == "Purchase":
						decision.orphan = True
				return decision
			return None
		return wrapper

	token = _active.set(ctx)
	installed = False
	try:
		with _lock:
			if not _users:
				for name in names:
					original = getattr(api, name)
					_patched.append((api, name, original))
					setattr(api, name, wrap(name, original))
			_users += 1
			installed = True
		yield ctx
	finally:
		if installed:
			with _lock:
				_users -= 1
				if not _users:
					while _patched:
						module, name, original = _patched.pop()
						setattr(module, name, original)
		_active.reset(token)


def _snapshot(opening) -> dict:
	from retail_store.pos.helcim_reconciliation import helcim_reconciliation

	data = {}
	data["result"] = helcim_reconciliation(opening, collect=data)
	return data


def _convert(value, source: str, target: str):
	dt = get_datetime(value)
	if dt.tzinfo is None:
		dt = dt.replace(tzinfo=ZoneInfo(source))
	return dt.astimezone(ZoneInfo(target)).replace(tzinfo=None)


def _remote_transactions(client, start, end) -> list[dict]:
	"""Helcim lists the merchant account by date; device codes are not a query filter."""
	system = get_system_timezone() or "America/Edmonton"
	remote_start = _convert(start, system, "America/Edmonton")
	remote_end = _convert(end, system, "America/Edmonton")
	# Include adjacent dates in case the remote date bounds are exclusive, then
	# filter by the exact session window below.
	date_from = str(remote_start.date() - timedelta(days=1))
	date_to = str(remote_end.date() + timedelta(days=1))
	limit = 1000
	page = 1
	seen = set()
	out = []
	while True:
		if page == 1:
			response = client.list_card_transactions(date_from=date_from, date_to=date_to)
		else:
			response = client.request("GET", "/card-transactions", params={
				"dateFrom": date_from, "dateTo": date_to, "limit": limit, "page": page,
			})
		rows = response.data
		if not isinstance(rows, list):
			raise RuntimeError("Helcim returned an unexpected transaction list.")
		added = 0
		for row in rows:
			if not isinstance(row, dict) or not row.get("transactionId"):
				raise RuntimeError("Helcim returned a transaction without an id.")
			tid = str(row["transactionId"])
			if tid not in seen:
				seen.add(tid)
				added += 1
				out.append(row)
		if len(rows) < limit:
			return out
		if not added or page >= 100:
			raise RuntimeError("Could not read every page of Helcim transactions.")
		page += 1


def _remote_type(row) -> str:
	return {"refund": "Refund", "reverse": "Reverse"}.get(str(row.get("type") or "purchase").lower(), "Purchase")


def _scan_remote(opening, data):
	from helcim_integration.api.state import map_helcim_status
	from retail_store.pos.helcim import _api

	start = get_datetime(opening.period_start_date)
	end = get_datetime(opening.get("period_end_date") or now_datetime())
	client = _api().get_client()
	rows = _remote_transactions(client, start, end)
	transactions = list(data.get("transactions", {}).values())
	devices = set(data.get("devices") or [])
	devices.update(t.get("device_code") for t in transactions if t.get("device_code"))
	session_numbers = {str(t.get("invoice_number")) for t in transactions if t.get("invoice_number")}

	selected = []
	system = get_system_timezone() or "America/Edmonton"
	for row in rows:
		if map_helcim_status(row.get("status")) != "Approved":
			continue
		if str(row.get("type") or "purchase").lower() in ("preauth", "verify"):
			continue
		if not row.get("dateCreated"):
			raise RuntimeError("Helcim returned a transaction without a creation time.")
		when = _convert(row["dateCreated"], "America/Edmonton", system)
		if not (start.replace(microsecond=0) <= when <= end):
			continue
		device = str(row.get("deviceCode") or "")
		number = str(row.get("invoiceNumber") or "")
		if device and device not in devices and number not in session_numbers:
			continue
		selected.append((row, when))

	if not selected:
		return
	ids = [str(row["transactionId"]) for row, _when in selected]
	local = frappe.get_all(
		TRANSACTION,
		filters={"transaction_id": ["in", ids]},
		fields=["name", "transaction_id", "status", "transaction_type", "amount"],
		limit_page_length=0,
	)
	by_id = {str(t.get("transaction_id")): t for t in local}
	existing = {e["key"] for e in _events(opening) if e.get("event") == "issue"}

	for row, when in selected:
		tid = str(row["transactionId"])
		match = by_id.get(tid)
		if match and match.get("status") in SUCCESS:
			continue
		kind = _remote_type(row)
		t = frappe._dict(
			name="", transaction_id=tid, amount=flt(row.get("amount")),
			transaction_type=kind, status="Approved",
		)
		if any(_explicit(t, p) and _same_amount(t, p) for p in data.get("payments", [])):
			continue
		if _attached_elsewhere(t):
			continue
		number = str(row.get("invoiceNumber") or "")
		related = match
		if not related and number:
			related = next((
				x for x in transactions
				if str(x.get("invoice_number") or "") == number
				and (x.get("transaction_type") or "Purchase") == kind
				and (not x.get("transaction_id") or str(x.get("transaction_id")) == tid)
			), None)
		if related and "local:" + related.get("name") in existing:
			continue
		key = "remote:" + tid
		if key in existing:
			continue
		warning = REMOTE_WARNING
		if related and related.get("status") in FINAL_OPEN and kind == "Purchase":
			warning = LATE_WARNING
		amount = abs(flt(row.get("amount"), 2))
		_write(opening, {
			"event": "issue",
			"key": key,
			"kind": "remote",
			"transaction": "",
			"transaction_id": tid,
			"invoice": related.get("invoice") or "" if related else "",
			"invoice_number": number,
			"amount": -amount if kind in ("Refund", "Reverse") else amount,
			"type": kind,
			"time": str(when),
			"device_code": str(row.get("deviceCode") or ""),
			"warning": warning,
		}, f"{warning} Helcim transaction {tid}.")
		existing.add(key)


def _failure(errors, exc):
	errors.append(str(exc) or type(exc).__name__)
	# The exception text is deliberately not sent to the browser.
	frappe.logger("retail_store").warning("Helcim close check failed: %s", type(exc).__name__)


def _remember_existing(opening, data):
	"""Include late approvals that a webhook or the background poll found before Close."""
	result = data["result"]
	unmatched = {t["transaction"] for t in result.get("unmatched_transactions", [])}
	issues = {e["key"]: e for e in _events(opening) if e.get("event") == "issue"}
	for name, t in data.get("transactions", {}).items():
		if name not in unmatched or t.get("status") != "Approved":
			continue
		key = "local:" + name
		if key in issues or (t.get("transaction_id") and "remote:" + str(t.get("transaction_id")) in issues):
			continue
		unknown = t.get("orphan_approval") and not t.get("invoice")
		if not (t.get("late_approval") or unknown):
			continue
		if _attached_elsewhere(t):
			continue
		warning = _warning(None, t.get("transaction_type"))
		previous = str(t.get("reconciliation_note") or "")
		note = f"Approved – no sale. {warning}"
		frappe.db.set_value(TRANSACTION, name, {
			"reconciliation_status": "Needs Review",
			"reconciliation_note": previous if warning in previous else ((previous + "\n" + note).strip()),
		})
		_write(opening, {
			"event": "issue", "key": key, "kind": "late", "transaction": name,
			"transaction_id": str(t.get("transaction_id") or ""),
			"invoice": t.get("invoice") or "", "warning": warning,
		}, warning + " " + name)
		issues[key] = True


def _resolved(issue, data) -> bool:
	if issue["kind"] == "late":
		t = data.get("transactions", {}).get(issue["transaction"])
		if t is None:
			return False
	elif issue["kind"] == "remote":
		rows = frappe.get_all(
			TRANSACTION,
			filters={"transaction_id": issue["transaction_id"]},
			fields=["name", "transaction_id", "status", "transaction_type", "amount", "invoice", "invoice_doctype"],
			limit_page_length=1,
		)
		t = rows[0] if rows else frappe._dict(
			name="", transaction_id=issue["transaction_id"], amount=issue["amount"],
			transaction_type=issue["type"], status="Approved",
		)
	else:
		return False

	if (t.get("transaction_type") or "Purchase") == "Purchase" and t.get("status") in ("Refunded", "Reversed"):
		return True
	name = t.get("name")
	if name and name in data.get("transactions", {}) and t.get("status") in SUCCESS:
		unmatched = {x["transaction"] for x in data["result"].get("unmatched_transactions", [])}
		if name not in unmatched:
			return True
	if any(_explicit(t, p) and _same_amount(t, p) for p in data.get("payments", [])):
		return True
	return _attached_elsewhere(t)


def _assemble(opening, data) -> dict:
	result = data["result"]
	events = _events(opening)
	acks = {e["key"]: e for e in events if e.get("event") == "ack"}
	recovered = {e["key"] for e in events if e.get("event") == "recovered"}
	can_ack = is_manager()
	issues = []
	unmatched = list(result.get("unmatched_transactions") or [])

	for e in events:
		if e.get("event") != "issue":
			continue
		key = e["key"]
		if e["kind"] == "unavailable" and key in recovered:
			continue
		if e["kind"] != "unavailable" and _resolved(e, data):
			continue
		ack = acks.get(key)
		item = {
			"key": key,
			"kind": e["kind"],
			"warning": e["warning"],
			"requires_acknowledgement": not bool(ack),
			"acknowledged": bool(ack),
			"acknowledgement_note": ack.get("note", "") if ack else "",
			"acknowledged_by": ack.get("user", "") if ack else "",
		}
		if e["kind"] == "late":
			t = data.get("transactions", {}).get(e["transaction"]) or frappe.get_doc(TRANSACTION, e["transaction"])
			from retail_store.pos.helcim_reconciliation import _signed

			item.update({
				"transaction": e["transaction"],
				"transaction_id": str(t.get("transaction_id") or e.get("transaction_id") or ""),
				"invoice": t.get("invoice") or "",
				"amount": _signed(t),
				"type": t.get("transaction_type") or "Purchase",
				"time": str(t.get("approved_at") or t.get("creation") or ""),
				"status": "Approved – no sale",
				"reconciliation_note": t.get("reconciliation_note") or e["warning"],
			})
			unmatched = [x for x in unmatched if x.get("transaction") != e["transaction"]]
			unmatched.append(item)
		elif e["kind"] == "remote":
			item.update({k: e.get(k, "") for k in (
				"transaction", "transaction_id", "invoice", "invoice_number", "amount", "type", "time"
			)})
			item["status"] = "Approved – no sale"
			# Avoid showing the same charge twice if a webhook created a local row later.
			unmatched = [
				x for x in unmatched
				if not x.get("transaction_id") or str(x.get("transaction_id")) != str(e["transaction_id"])
				or x.get("key")
			]
			unmatched.append(item)
		issues.append(item)

	if issues:
		result["unmatched_transactions"] = unmatched
		result["card_check_issues"] = issues
		result["can_acknowledge_cards"] = can_ack
		result["card_close_blocked"] = any(i["requires_acknowledgement"] for i in issues)
		failed = [i for i in issues if i["kind"] == "unavailable"]
		if failed:
			result["card_check_warning"] = failed[0]["warning"]
	return result


def check_close(opening) -> dict:
	"""Recheck Helcim. Stores findings and never creates a payment."""
	data = _snapshot(opening)
	if not data["result"].get("available"):
		return data["result"]

	transactions = data.get("transactions", {})
	candidates = [t for t in transactions.values() if needs_recheck(t)]
	has_settings = frappe.db.exists("DocType", "Helcim Settings")
	enabled = bool(has_settings and cint(frappe.db.get_single_value("Helcim Settings", "enabled")))
	company = frappe.db.get_single_value("Helcim Settings", "company") if has_settings else None
	same_company = not company or not opening.get("company") or company == opening.get("company")
	uses_helcim = bool(data.get("devices") or transactions)
	errors = []
	logs = getattr(frappe.local, "message_log", None)
	log_start = len(logs) if isinstance(logs, list) else 0

	from retail_store.pos import helcim_manual_cancel

	for t in candidates:
		try:
			txn = frappe.get_doc(TRANSACTION, t.name)
			if not needs_recheck(txn):
				continue
			with closing_lookup(opening, txn, data.get("payments", [])) as ctx:
				ctx["authorized"] = True
				helcim_manual_cancel._lookup(txn.name, closing=True)
		except Exception as exc:
			_failure(errors, exc)
			break
		finally:
			# Keep the finding even if a later step of the same lookup failed.
			current = frappe.get_doc(TRANSACTION, t.name)
			if current.get("status") in SUCCESS and t.get("status") not in SUCCESS:
				existing = _events(opening)
				if not any(e.get("key") == "local:" + t.name and e.get("event") == "issue" for e in existing):
					if not (_initial_sale(current, data.get("payments", [])) or _attached_elsewhere(current)):
						record_after_lookup(opening, t, current, data.get("payments", []))

	if not errors and enabled and same_company and uses_helcim:
		try:
			_scan_remote(opening, _snapshot(opening))
		except Exception as exc:
			_failure(errors, exc)

	if errors and isinstance(logs, list):
		del logs[log_start:]

	data = _snapshot(opening)
	_remember_existing(opening, data)
	events = _events(opening)
	recovered = {e["key"] for e in events if e.get("event") == "recovered"}
	outages = [
		e for e in events
		if e.get("event") == "issue" and e.get("kind") == "unavailable" and e["key"] not in recovered
	]
	if errors and not outages:
		_write(opening, {
			"event": "issue", "key": "unavailable:" + uuid.uuid4().hex,
			"kind": "unavailable", "warning": OFFLINE_WARNING,
		}, OFFLINE_WARNING)
	elif not errors:
		for outage in outages:
			_write(opening, {"event": "recovered", "key": outage["key"]}, "Helcim card check completed.")

	# Reload transaction notes only when findings were written.
	if _events(opening):
		data = _snapshot(opening)
	return _assemble(opening, data)


def record_after_lookup(opening, original, current, payments):
	ctx = {"opening": opening, "name": current.name, "original": {k: original.get(k) for k in ("name", "status", "invoice", "invoice_doctype", "transaction_type")}, "payments": payments}
	token = _active.set(ctx)
	try:
		record_approval(current)
		frappe.db.set_value(TRANSACTION, current.name, {
			"invoice": current.get("invoice"),
			"invoice_doctype": current.get("invoice_doctype"),
			"reconciliation_note": current.get("reconciliation_note"),
			"reconciliation_status": current.get("reconciliation_status"),
			"orphan_approval": current.get("orphan_approval") or 0,
			"late_approval": current.get("late_approval") or 0,
		})
	finally:
		_active.reset(token)


@frappe.whitelist(methods=["POST"])
def acknowledge_close_card(pos_opening_entry: str, issue: str, note: str = "") -> dict:
	from retail_store.pos.access import check_profile, require_till

	require_till()
	if not is_manager():
		frappe.throw(_("Only a Store Manager can acknowledge card warnings."), frappe.PermissionError)
	note = str(note or "").strip()
	if not note:
		frappe.throw(_("Enter a note to acknowledge this card warning."))
	if len(note) > 1000:
		frappe.throw(_("Keep the acknowledgement note to 1000 characters or fewer."))
	opening = frappe.get_doc("POS Opening Entry", pos_opening_entry, for_update=True)
	if opening.docstatus != 1 or opening.status != "Open":
		frappe.throw(_("This register is not open any more. Refresh the page."))
	check_profile(opening.pos_profile)
	result = _assemble(opening, _snapshot(opening))
	found = next((i for i in result.get("card_check_issues", []) if i["key"] == issue), None)
	if not found:
		frappe.throw(_("This card warning is no longer open. Refresh the page."))
	if found["acknowledged"]:
		frappe.throw(_("This card warning has already been acknowledged."))
	user = frappe.session.user
	_write(opening, {"event": "ack", "key": issue, "user": user, "note": note},
		   f"Store Manager {user} acknowledged {issue}: {note}")
	if found.get("transaction"):
		previous = frappe.db.get_value(TRANSACTION, found["transaction"], "reconciliation_note") or ""
		frappe.db.set_value(TRANSACTION, found["transaction"], "reconciliation_note",
							(previous + f"\nAcknowledged by {user}: {note}").strip())
	return {"acknowledged": True, "issue": issue}


def enforce_close(opening) -> dict | None:
	"""Run immediately before closing. Preserve findings if the close is refused."""
	if not frappe.db.exists("DocType", TRANSACTION):
		return None
	result = check_close(opening)
	if result.get("card_close_blocked"):
		# Helcim's recheck commits approvals. Persist their warnings too, because
		# raising this error would otherwise roll the request back.
		frappe.db.commit()
		if result.get("card_check_warning"):
			message = _(OFFLINE_WARNING)
			if any(i["kind"] != "unavailable" and i["requires_acknowledgement"]
				   for i in result.get("card_check_issues", [])):
				message += " " + _("There are also approved card transactions that need a Store Manager's acknowledgement.")
		else:
			message = _("A Store Manager must acknowledge each approved card transaction with no recorded sale, with a note, before closing.")
		frappe.throw(message, title=_("Check card transactions"))
	return result


def before_closing_submit(doc, method=None):
	if not frappe.db.exists("DocType", TRANSACTION):
		return
	if not doc.flags.get("retail_close_card_checked"):
		opening = frappe.get_doc("POS Opening Entry", doc.pos_opening_entry)
		enforce_close(opening)
