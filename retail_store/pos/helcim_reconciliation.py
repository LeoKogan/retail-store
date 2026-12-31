"""Read-only comparison of stored Helcim transactions and register payments."""

import frappe
from frappe.utils import flt, now_datetime


def _signed(txn) -> float:
	amount = abs(flt(txn.get("amount"), 2))
	if txn.get("transaction_type") in {"Refund", "Reverse"}:
		return -amount
	return amount


def _successful(txn) -> bool:
	kind = txn.get("transaction_type") or "Purchase"
	status = txn.get("status")
	if kind in {"Refund", "Reverse"}:
		return status in {"Approved", "Refunded", "Reversed"}
	return status in {"Approved", "Refunded", "Reversed"}


def match_transactions(transactions: list, payments: list) -> dict:
	"""Match each successful Helcim transaction to at most one register payment."""
	successful = [t for t in transactions if _successful(t)]
	used = set()
	matched = []
	unmatched_transactions = []

	def same_amount(t, p):
		return round(_signed(t) * 100) == round(flt(p.get("amount"), 2) * 100)

	def explicit(t, p):
		link = str(p.get("helcim_transaction") or "")
		ref = str(p.get("reference_no") or "")
		if link:
			return link == str(t.get("name") or "")
		if ref:
			return ref in {str(t.get("name") or ""), str(t.get("transaction_id") or "")} - {""}
		return False

	# Resolve identifier matches first so fallback matching cannot consume them.
	remaining = []
	for t in successful:
		found = next((i for i, p in enumerate(payments) if i not in used and explicit(t, p) and same_amount(t, p)), None)
		if found is None:
			remaining.append(t)
		else:
			used.add(found)
			matched.append((t, payments[found]))

	for t in remaining:
		found = next((
			i for i, p in enumerate(payments)
			if i not in used
			and not p.get("helcim_transaction")
			and not p.get("reference_no")
			and p.get("parent") == t.get("invoice")
			and p.get("parenttype") == t.get("invoice_doctype")
			and same_amount(t, p)
		), None)
		if found is None:
			unmatched_transactions.append({
				"transaction": t.get("name"),
				"transaction_id": t.get("transaction_id") or "",
				"invoice": t.get("invoice") or "",
				"amount": _signed(t),
				"type": t.get("transaction_type") or "Purchase",
				"time": str(t.get("approved_at") or t.get("creation") or ""),
			})
		else:
			used.add(found)
			matched.append((t, payments[found]))

	unmatched_payments = [
		{
			"invoice": p.get("parent"),
			"transaction": p.get("helcim_transaction") or "",
			"reference_no": p.get("reference_no") or "",
			"amount": flt(p.get("amount"), 2),
		}
		for i, p in enumerate(payments) if i not in used
	]
	unresolved = [
		{
			"transaction": t.get("name"),
			"invoice": t.get("invoice") or "",
			"amount": _signed(t),
			"status": t.get("status"),
			"time": str(t.get("creation") or ""),
		}
		for t in transactions if t.get("status") in {"Pending", "Timed Out"}
	]
	return {
		"available": True,
		"matched_count": len(matched),
		"helcim_total": flt(sum(_signed(t) for t in successful), 2),
		"register_total": flt(sum(flt(p.get("amount")) for p in payments), 2),
		"unmatched_transactions": unmatched_transactions,
		"unmatched_payments": unmatched_payments,
		"unresolved": unresolved,
	}


def helcim_reconciliation(opening, collect: dict | None = None) -> dict:
	from retail_store.pos.close_preview import payments_net_of_change, session_invoices

	doctype = "Sales Invoice"
	invoices = session_invoices(opening)
	installed = frappe.db.exists("DocType", "Helcim Transaction")
	mode = "Helcim Card"
	if frappe.db.exists("DocType", "Helcim Settings"):
		mode = frappe.db.get_single_value("Helcim Settings", "mode_of_payment") or mode
	modes = {mode, "Helcim Card"}

	fields = ["name", "parent", "parenttype", "mode_of_payment", "amount", "reference_no"]
	has_link = frappe.get_meta("Sales Invoice Payment").has_field("helcim_transaction")
	if has_link:
		fields.append("helcim_transaction")
	payments = []
	if invoices:
		for p in payments_net_of_change(doctype, invoices, fields):
			if flt(p.get("amount")) and (p.get("mode_of_payment") in modes or p.get("helcim_transaction")):
				payments.append(p)

	if not installed:
		result = match_transactions([], payments)
		result["available"] = False
		return result

	txn_fields = [
		"name", "creation", "approved_at", "status", "transaction_type", "amount",
		"transaction_id", "device_code", "pos_profile", "invoice", "invoice_doctype", "company",
	]
	if collect is not None:
		txn_fields += ["invoice_number", "late_approval", "orphan_approval", "reconciliation_note", "reconciliation_status"]
	start = opening.period_start_date
	end = opening.get("period_end_date") or now_datetime()
	devices = set()
	if frappe.db.exists("DocType", "Helcim Terminal"):
		devices = set(frappe.get_all(
			"Helcim Terminal", filters={"pos_profile": opening.pos_profile}, pluck="device_code"
		)) - {None, ""}

	transactions = {}
	for t in frappe.get_all(
		"Helcim Transaction",
		filters={"creation": ["between", [start, end]]},
		fields=txn_fields,
		order_by="creation asc",
		limit_page_length=0,
	):
		linked = t.get("invoice_doctype") == doctype and t.get("invoice") in invoices
		same_profile = t.get("pos_profile") == opening.pos_profile
		same_device = bool(t.get("device_code") and t.get("device_code") in devices)
		unknown_orphan = not t.get("pos_profile") and not t.get("device_code") and not t.get("invoice")
		if not (linked or same_profile or (not t.get("pos_profile") and same_device) or unknown_orphan):
			continue
		if t.get("company") and opening.get("company") and t.get("company") != opening.get("company"):
			continue
		# A later session of the same register should not include a sale assigned elsewhere.
		if not linked and t.get("invoice") and t.get("invoice_doctype") in {"Sales Invoice", "POS Invoice"}:
			dt = t.get("invoice_doctype")
			if frappe.get_meta(dt).has_field("retail_opening_entry"):
				other = frappe.db.get_value(dt, t.get("invoice"), "retail_opening_entry")
				if other and other != opening.name:
					continue
		transactions[t.name] = t

	# Include records referenced directly by this session's invoices even if their
	# creation falls outside the reconstructed time window.
	linked_names = [p.get("helcim_transaction") for p in payments if p.get("helcim_transaction")]
	if linked_names:
		for t in frappe.get_all("Helcim Transaction", filters={"name": ["in", linked_names]}, fields=txn_fields, limit_page_length=0):
			transactions.setdefault(t.name, t)
	if invoices:
		for t in frappe.get_all(
			"Helcim Transaction",
			filters={"invoice_doctype": doctype, "invoice": ["in", invoices]},
			fields=txn_fields,
			limit_page_length=0,
		):
			transactions.setdefault(t.name, t)

	if collect is not None:
		collect.update(transactions=transactions, payments=payments, devices=devices)
	result = match_transactions(list(transactions.values()), payments)
	from retail_store.pos.helcim_manual_cancel import manual_cancellations

	result["manual_cancellations"] = manual_cancellations(list(transactions.values()))
	return result
