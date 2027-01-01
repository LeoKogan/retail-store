"""Opening and closing slips, and discrepancy notifications after a register closes."""

import math
from types import SimpleNamespace

import frappe
from frappe import _
from frappe.utils import flt, get_datetime


def supplemental_details(details, amount):
	"""Keep the web register's denomination breakdown beside its existing total.

	This is additional receipt information. It never changes the submitted amount
	or adds a new reason for an otherwise valid open or close to fail.
	"""
	if details is None or details == "":
		return None
	from retail_store.pos.web_denominations import web_denominations

	try:
		details = frappe.parse_json(details)
		if not isinstance(details, dict):
			raise ValueError("Denomination details must be a mapping.")
		denominations = web_denominations()
		known = {d["key"] for d in denominations}
		if set(details) - known:
			raise ValueError("Unknown denomination in receipt details.")
		lines = []
		for d in denominations:
			number = float(details.get(d["key"]) or 0)
			if not math.isfinite(number) or number < 0 or not number.is_integer():
				raise ValueError("Denomination counts must be non-negative whole numbers.")
			cents = int(round(d["value"] * 100))
			lines.append({
				"key": d["key"], "label": d["label"], "value_cents": cents,
				"count": int(number), "amount_cents": cents * int(number),
			})
		if flt(sum(line["amount_cents"] for line in lines) / 100, 2) != flt(amount, 2):
			raise ValueError("Denomination details do not match the recorded cash total.")
		return lines
	except Exception:
		frappe.log_error(title="Register slip denomination details failed", message=frappe.get_traceback())
		return None


def _name(user):
	if not user:
		return ""
	return frappe.db.get_value("User", user, "full_name") or user


def _time(value):
	return get_datetime(value).strftime("%Y-%m-%d %H:%M") if value else ""


def _address_for(link_doctype, link_name):
	if not link_name:
		return None
	links = frappe.get_all(
		"Dynamic Link",
		filters={"parenttype": "Address", "link_doctype": link_doctype, "link_name": link_name},
		pluck="parent",
	)
	if not links:
		return None
	rows = frappe.get_all(
		"Address", filters={"name": ["in", links], "disabled": 0}, pluck="name",
		order_by="is_primary_address desc, creation asc", limit_page_length=1,
	)
	return rows[0] if rows else None


def store_details(pos_profile, company):
	profile = frappe.get_cached_doc("POS Profile", pos_profile)
	company_name = frappe.get_cached_value("Company", company, "company_name") or company
	store = company_name
	address_name = None
	for field in ("address", "company_address", "custom_address"):
		if profile.get(field):
			address_name = profile.get(field)
			break

	warehouse = profile.get("warehouse")
	if warehouse and frappe.db.exists("DocType", "Store Outlets"):
		outlet = frappe.db.get_value(
			"Store Outlets", {"warehouse": warehouse}, ["name", "outlet_name", "outlet_address"], as_dict=True
		)
		if outlet:
			store = outlet.get("outlet_name") or outlet.get("name") or company_name
			address_name = address_name or outlet.get("outlet_address")
	if not address_name:
		address_name = _address_for("Warehouse", warehouse) or _address_for("Company", company)

	lines = []
	if address_name:
		address = frappe.db.get_value(
			"Address", address_name,
			["address_line1", "address_line2", "city", "state", "pincode", "country", "phone"],
			as_dict=True,
		)
		if address:
			region = ", ".join(str(address.get(k)) for k in ("city", "state") if address.get(k))
			region = " ".join(str(v) for v in (region, address.get("pincode")) if v)
			lines = [str(v) for v in (
				address.get("address_line1"), address.get("address_line2"), region,
				address.get("country"), address.get("phone")
			) if v]
	return {"store": store, "company": company_name, "address": lines}


def _difference_label(difference):
	if difference < 0:
		return "short"
	if difference > 0:
		return "over"
	return "balanced"


def build_slip(count_name):
	"""Build a slip from saved records, so reprinting also works after reloading the page."""
	from retail_store.pos.cash import _company_currency, _is_drawer_cash
	from retail_store.pos.exchange import EXCHANGE_MODE

	count = frappe.get_doc("Register Cash Count", count_name)
	kind = count.count_type
	opening_name = count.pos_opening_entry
	closing_name = count.get("pos_closing_entry")
	counts = frappe.get_all(
		"Register Cash Count",
		filters={"pos_opening_entry": opening_name, "count_type": kind},
		pluck="name", order_by="creation asc",
	) or [count_name]
	documents = [count if name == count_name else frappe.get_doc("Register Cash Count", name) for name in counts]

	slip = {
		"name": count.name,
		"kind": kind,
		"register": count.pos_profile,
		"cashier": _name(count.user),
		"time": _time(count.counted_at),
		"opening": opening_name,
		"closing": closing_name,
		"currency": _company_currency(count.company),
		**store_details(count.pos_profile, count.company),
		"denominations": [],
		"note": next((d.get("notes") for d in documents if d.get("notes")), "") or "",
	}
	denomination_lines = {}
	for doc in documents:
		for line in doc.get("lines") or []:
			key = flt(line.face_value)
			row = denomination_lines.setdefault(key, {
				"label": line.denomination, "value": key, "count": 0, "amount": 0,
			})
			row["count"] += int(line.count or 0)
			row["amount"] = flt(row["amount"] + flt(line.amount), 2)
	slip["denominations"] = [denomination_lines[k] for k in sorted(denomination_lines)]
	slip["has_denominations"] = bool(denomination_lines)
	slip["counted"] = flt(sum(flt(d.counted_amount) for d in documents), 2)

	if kind == "Opening":
		opening = frappe.get_doc("POS Opening Entry", opening_name)
		slip["counted"] = flt(sum(flt(d.opening_amount) for d in opening.balance_details), 2)
		return slip

	closing = frappe.get_doc("POS Closing Entry", closing_name)
	expected = counted = 0.0
	payments = []
	for row in closing.payment_reconciliation:
		mode = row.mode_of_payment
		if mode == EXCHANGE_MODE:
			continue
		mode_type = frappe.db.get_value("Mode of Payment", mode, "type")
		is_cash = _is_drawer_cash(mode, mode_type)
		if is_cash:
			expected += flt(row.expected_amount)
			counted += flt(row.closing_amount)
		payments.append({
			"mode_of_payment": mode,
			"is_cash": bool(is_cash),
			"expected": flt(row.expected_amount, 2),
			"counted": flt(row.closing_amount, 2),
			"difference": flt(flt(row.closing_amount) - flt(row.expected_amount), 2),
		})
	expected, counted = flt(expected, 2), flt(counted, 2)
	difference = flt(counted - expected, 2)
	slip.update(expected=expected, counted=counted, difference=difference,
				difference_type=_difference_label(difference), payments=payments)

	from retail_store.pos.till_cash import get_submitted_movements

	movements = get_submitted_movements(opening_name)
	slip["cash_in"] = flt(sum(abs(flt(m.get("amount"))) for m in movements if m.get("direction") == "In"), 2)
	slip["cash_out"] = flt(sum(abs(flt(m.get("amount"))) for m in movements if m.get("direction") == "Out"), 2)
	return slip


@frappe.whitelist()
def get_slip(pos_profile, kind=None, entry=None):
	"""The requested slip, or the latest saved opening or closing slip of this register."""
	from retail_store.pos.access import check_profile, require_till

	require_till()
	check_profile(pos_profile)
	filters = {"pos_profile": pos_profile}
	if kind:
		if kind not in ("Opening", "Closing"):
			frappe.throw(_("Unknown register slip type."))
		filters["count_type"] = kind
	if entry:
		filters["pos_closing_entry" if kind == "Closing" else "pos_opening_entry"] = entry
	names = frappe.get_all(
		"Register Cash Count", filters=filters, pluck="name",
		order_by="counted_at desc, creation desc", limit_page_length=1,
	)
	if not names:
		# A register without a drawer cash method still has opening and closing entries.
		slip = _slip_without_count(pos_profile, kind, entry)
	else:
		slip = build_slip(names[0])
	if slip and slip.get("kind") == "Closing":
		from retail_store.pos.blind_cash import filter_slip, is_blind

		if is_blind():
			return filter_slip(slip)
	return slip


def _slip_without_count(pos_profile, kind, entry):
	opening_filters = {"pos_profile": pos_profile, "docstatus": 1}
	closing_filters = {"pos_profile": pos_profile, "docstatus": 1}
	if entry:
		if kind == "Closing":
			closing_filters["name"] = entry
		else:
			opening_filters["name"] = entry
	candidates = []
	for slip_kind, doctype, filters in (
		("Opening", "POS Opening Entry", opening_filters),
		("Closing", "POS Closing Entry", closing_filters),
	):
		if kind and kind != slip_kind:
			continue
		rows = frappe.get_all(doctype, filters=filters, pluck="name", order_by="creation desc", limit_page_length=1)
		if rows:
			doc = frappe.get_doc(doctype, rows[0])
			candidates.append((str(doc.creation), slip_kind, doc))
	if not candidates:
		return None
	_, slip_kind, doc = max(candidates, key=lambda c: c[0])
	from retail_store.pos.cash import _company_currency, _is_drawer_cash

	is_close = slip_kind == "Closing"
	opening_name = doc.pos_opening_entry if is_close else doc.name
	slip = {
		"name": doc.name, "kind": slip_kind, "register": pos_profile,
		"cashier": _name(doc.get("user") or doc.owner),
		"time": _time(doc.creation if is_close else doc.period_start_date),
		"opening": opening_name, "closing": doc.name if is_close else None,
		"currency": _company_currency(doc.company),
		**store_details(pos_profile, doc.company),
		"denominations": [], "has_denominations": False, "note": "",
	}
	if not is_close:
		slip["counted"] = flt(sum(flt(d.opening_amount) for d in doc.balance_details), 2)
		return slip

	from retail_store.pos.exchange import EXCHANGE_MODE
	from retail_store.pos.till_cash import get_submitted_movements

	payments = []
	for row in doc.payment_reconciliation:
		if row.mode_of_payment == EXCHANGE_MODE:
			continue
		payments.append({
			"mode_of_payment": row.mode_of_payment,
			"is_cash": bool(_is_drawer_cash(row.mode_of_payment, frappe.db.get_value("Mode of Payment", row.mode_of_payment, "type"))),
			"expected": flt(row.expected_amount, 2),
			"counted": flt(row.closing_amount, 2),
			"difference": flt(flt(row.closing_amount) - flt(row.expected_amount), 2),
		})
	expected = flt(sum(p["expected"] for p in payments if p["is_cash"]), 2)
	counted = flt(sum(p["counted"] for p in payments if p["is_cash"]), 2)
	difference = flt(counted - expected, 2)
	movements = get_submitted_movements(opening_name)
	slip.update(
		payments=payments, expected=expected, counted=counted, difference=difference,
		difference_type=_difference_label(difference),
		cash_in=flt(sum(abs(flt(m.get("amount"))) for m in movements if m.get("direction") == "In"), 2),
		cash_out=flt(sum(abs(flt(m.get("amount"))) for m in movements if m.get("direction") == "Out"), 2),
	)
	return slip


def card_acknowledgements(opening_name):
	from retail_store.pos.helcim_close_check import _events

	events = _events(SimpleNamespace(name=opening_name))
	issues = {e.get("key"): e for e in events if e.get("event") == "issue"}
	result = []
	for e in events:
		if e.get("event") != "ack":
			continue
		issue = issues.get(e.get("key")) or {}
		if issue.get("kind") not in ("late", "remote"):
			continue
		result.append({
			"transaction": str(issue.get("transaction_id") or issue.get("transaction") or e.get("key") or ""),
			"amount": issue.get("amount"),
			"warning": issue.get("warning") or "",
			"by": _name(e.get("user")),
			"note": e.get("note") or "",
		})
	return result


def threshold():
	value = frappe.db.get_single_value("Retail Store Settings", "cash_difference_alert")
	return flt(1 if value is None or value == "" else value)


def _closing_cash(closing):
	from retail_store.pos.cash import _is_drawer_cash

	cash = [
		row for row in closing.payment_reconciliation
		if _is_drawer_cash(row.mode_of_payment, frappe.db.get_value("Mode of Payment", row.mode_of_payment, "type"))
	]
	return cash, flt(
		sum(flt(row.closing_amount) for row in cash) - sum(flt(row.expected_amount) for row in cash), 2
	)


def schedule_discrepancy(closing):
	"""Queue only after commit. Notification trouble must never undo or block a close."""
	try:
		cash, difference = _closing_cash(closing)
		if not cash or abs(difference) <= threshold():
			return
		closing_name = closing.name

		def enqueue():
			try:
				frappe.enqueue(
					"retail_store.pos.register_slip.send_discrepancy",
					queue="default",
					closing_name=closing_name,
					job_id=f"register-discrepancy-{closing_name}",
					deduplicate=True,
				)
			except Exception:
				frappe.log_error(title="Register discrepancy queue failed", message=frappe.get_traceback())

		frappe.db.after_commit.add(enqueue)
	except Exception:
		frappe.log_error(title="Register discrepancy notification failed", message=frappe.get_traceback())


def money_text(value, currency=None):
	value = flt(value, 2)
	text = f"\u0024{abs(value):,.2f}" if not currency or currency == "CAD" else f"{abs(value):,.2f} {currency}"
	return ("-" if value < 0 else "") + text


def send_discrepancy(closing_name):
	try:
		from retail_store import staff_notifications as n

		closing = frappe.get_doc("POS Closing Entry", closing_name)
		if closing.docstatus != 1:
			return False
		cash, difference = _closing_cash(closing)
		limit = threshold()
		if not cash or abs(difference) <= limit:
			return False
		subscribers = n.get_subscribers(n.REGISTER_DISCREPANCY, record_notes=True)
		if not n.has_subscribers(subscribers):
			return False

		names = frappe.get_all(
			"Register Cash Count",
			filters={"pos_closing_entry": closing_name, "count_type": "Closing"},
			pluck="name", order_by="creation asc", limit_page_length=1,
		)
		slip = build_slip(names[0]) if names else _slip_without_count(closing.pos_profile, "Closing", closing_name)
		currency = slip.get("currency")
		fmt = lambda value: money_text(value, currency)
		difference_text = f"{fmt(abs(slip['difference']))} {slip['difference_type']}"
		lines = [
			f"Register: {slip['register']}",
			f"Shift: {slip['opening']}",
			f"Closing entry: {closing_name}",
			f"Cashier: {slip['cashier']}",
			f"Closed: {slip['time']}",
			f"Expected cash: {fmt(slip['expected'])}",
			f"Counted cash: {fmt(slip['counted'])}",
			f"Difference: {difference_text}",
			"",
			"Denomination count:",
		]
		if slip.get("has_denominations"):
			lines += [
				f"{d['label']} x {d['count']} = {fmt(d['amount'])}"
				for d in slip["denominations"] if d["count"]
			] or ["No coins or bills counted."]
		else:
			lines.append(f"Total entered without a denomination breakdown: {fmt(slip['counted'])}")
		lines += ["", f"Cashier note: {slip.get('note') or 'None'}"]
		acks = card_acknowledgements(slip["opening"])
		lines += ["", "Helcim Approved – no sale acknowledgements:"]
		if acks:
			for a in acks:
				amount = f" ({fmt(a['amount'])})" if a.get("amount") not in (None, "") else ""
				lines.append(f"{a['transaction']}{amount}: {a['warning']} Acknowledged by {a['by']}: {a['note']}")
		else:
			lines.append("None")
		body = "\n".join(lines)
		return n.deliver(
			n.REGISTER_DISCREPANCY,
			subscribers,
			lambda: {
				"subject": f"Register Discrepancy: {slip['register']} – {difference_text}",
				"message": "<pre>" + frappe.utils.escape_html(body) + "</pre>",
			},
			lambda: n.join_text([
				f"{slip['register']}: cash {difference_text}",
				f"Expected {fmt(slip['expected'])}, counted {fmt(slip['counted'])}",
				f"{slip['cashier']} closed {slip['opening']} at {slip['time']}",
				f"Helcim approved, no sale: {len(acks)} acknowledged" if acks else "",
			], f"Note: {slip['note']}" if slip.get("note") else None),
		)
	except Exception:
		frappe.log_error(title="Register discrepancy notification failed", message=frappe.get_traceback())
		return False
