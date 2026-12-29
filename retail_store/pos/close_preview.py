"""Expected vs counted amounts for the web register Open / Close page.

The desk POS still uses a blind close. The web register shows expected
figures, as the owner asked: cash expected = opening float + cash sales
- cash refunds +/- till cash in/out.
"""

from __future__ import annotations

import frappe
from frappe.utils import flt

from retail_store.pos.access import require_till
from retail_store.pos.cash import _company_currency, _is_drawer_cash, _load_open_entry, _profile_modes
from retail_store.pos.denominations import denominations_for_client
from retail_store.pos.till_cash import get_submitted_movements, signed_amount
from retail_store.pos.web_denominations import total_from_counts, web_denominations


@frappe.whitelist()
def get_open_close_context(pos_profile: str | None = None) -> dict:
	require_till()
	from retail_store.pos.register import _open_shift

	shift = _open_shift()
	if not shift:
		from retail_store.pos.cash import get_register_context, list_pos_profiles

		profiles = list_pos_profiles()
		pos_profile = pos_profile or (profiles[0] if profiles else None)
		context = get_register_context(pos_profile) if pos_profile else {}
		context.update(
			{
				"mode": "open",
				"profiles": profiles,
				"denominations": web_denominations(),
				"desk_denominations": denominations_for_client(),
			}
		)
		return context

	opening = _load_open_entry(shift.name)
	preview = expected_rows(opening)
	outlet = None
	warehouse = frappe.db.get_value("POS Profile", opening.pos_profile, "warehouse")
	if warehouse:
		outlet = frappe.db.get_value("Store Outlets", {"warehouse": warehouse}, "name")
	from retail_store.pos.register import count_parked_for_shift

	return {
		"mode": "close",
		"pos_opening_entry": opening.name,
		"pos_profile": opening.pos_profile,
		"company": opening.company,
		"outlet": outlet or opening.company,
		"register": opening.pos_profile,
		"opening_time": str(opening.period_start_date),
		"closure_number": _next_closure_number(opening.company),
		"currency": _company_currency(opening.company),
		"denominations": web_denominations(),
		"modes": preview,
		"expected_help": "Expected is the amount the system processed this session for each payment method: submitted POS Invoice payments, minus refunds. Cash also includes the opening float and cash in/out. Compare it with the till and the terminal totals.",
		"parked_count": count_parked_for_shift(opening.name)["count"],
		**shift_return_totals(opening),
		"cash_movements": get_submitted_movements(opening.name),
	}


def processed_by_mode(opening) -> dict[str, float]:
	"""Sum of payments on submitted till sales in this session, minus refunds.

	Sales Invoice mode reads Sales Invoices created by the POS. POS Invoice
	mode reads POS Invoices. The cashier compares the total with the till
	and the payment terminals.
	"""
	from retail_store.pos.invoice_mode import get_sale_doctype

	doctype = get_sale_doctype()
	totals = {}
	filters = {
		"docstatus": 1,
		"pos_profile": opening.pos_profile,
		"owner": opening.user,
		"is_pos": 1,
		"creation": [">=", opening.period_start_date],
	}
	if doctype == "Sales Invoice" and frappe.get_meta("Sales Invoice").has_field("is_created_using_pos"):
		filters["is_created_using_pos"] = 1
	if frappe.get_meta(doctype).has_field("retail_opening_entry"):
		filters = {"docstatus": 1, "retail_opening_entry": opening.name, "is_pos": 1}
	invoices = frappe.get_all(doctype, filters=filters, pluck="name")

	for name in invoices:
		for row in frappe.get_all(
			"Sales Invoice Payment",
			filters={"parent": name, "parenttype": doctype},
			fields=["mode_of_payment", "amount"],
		):
			if not row.mode_of_payment:
				continue
			totals[row.mode_of_payment] = flt(totals.get(row.mode_of_payment, 0) + flt(row.amount), 2)
	return totals


def expected_rows(opening) -> list[dict]:
	processed = processed_by_mode(opening)
	opening_float = {d.mode_of_payment: flt(d.opening_amount) for d in opening.balance_details}

	# Cash in/out during the session.
	movements = get_submitted_movements(opening.name)
	net = flt(sum(signed_amount(m) for m in movements), 2)
	cash_mode = next(
		(m["mode_of_payment"] for m in _profile_modes(opening.pos_profile) if m["is_cash"]),
		None,
	)

	names = []
	for mode in _profile_modes(opening.pos_profile):
		if mode["mode_of_payment"] not in names:
			names.append(mode["mode_of_payment"])
	for name in list(processed) + list(opening_float):
		if name not in names:
			names.append(name)

	class Row:
		def __init__(self, opening_amount, expected_amount):
			self.opening_amount = opening_amount
			self.expected_amount = expected_amount

	rows = {}
	for name in names:
		mode_type = frappe.db.get_value("Mode of Payment", name, "type")
		expected = flt(processed.get(name, 0), 2)
		opened = flt(opening_float.get(name, 0), 2)
		if _is_drawer_cash(name, mode_type) or name == cash_mode:
			expected = flt(expected + opened + (net if name == cash_mode else 0), 2)
		rows[name] = Row(opened, expected)

	from retail_store.pos.register import _mode_hidden

	profile = frappe.get_cached_doc("POS Profile", opening.pos_profile)
	merged = {}
	for name, row in rows.items():
		# One row per payment type. Duplicate Loyalty rows are merged.
		key = name
		mode_type = frappe.db.get_value("Mode of Payment", name, "type")
		expected = flt(row.expected_amount, 2)
		hidden = _mode_hidden(profile, name)
		if hidden and not expected:
			continue
		system_tracked = _system_tracked(name, mode_type)
		entry = merged.get(key) or {
			"mode_of_payment": name,
			"is_cash": _is_drawer_cash(name, mode_type),
			"opening_amount": 0,
			"expected_amount": 0,
			"system_tracked": system_tracked,
			"hidden_on_till": hidden,
		}
		entry["opening_amount"] = flt(entry["opening_amount"] + flt(row.opening_amount), 2)
		entry["expected_amount"] = flt(entry["expected_amount"] + expected, 2)
		if system_tracked:
			entry["counted_amount"] = entry["expected_amount"]
			entry["difference"] = None
		else:
			entry["counted_amount"] = entry["expected_amount"] if not entry["is_cash"] else 0
			entry["difference"] = flt((entry["counted_amount"] or 0) - entry["expected_amount"], 2)
		merged[key] = entry
	return list(merged.values())


def _system_tracked(mode_of_payment: str, mode_type: str | None) -> bool:
	name = (mode_of_payment or "").lower()
	if "rounding" in name:
		return True
	if name in {"gift card", "loyalty", "store credit", "on account"}:
		return True
	if "loyalty" in name or "store credit" in name or "on account" in name:
		return True
	if name == "gift card":
		return True
	return False


def _next_closure_number(company: str) -> int:
	return frappe.db.count("POS Closing Entry", {"company": company, "docstatus": 1}) + 1



def shift_return_totals(opening) -> dict:
	"""Returns and exchanges posted during this opening, as separate lines.

	A return that is linked to a new sale is an exchange. Drawer cash only
	moves by the net cash on those documents, which is already in expected cash.
	"""
	rows = frappe.db.sql(
		"""
		select name, grand_total, is_return, retail_exchange_ref
		from `tabSales Invoice`
		where docstatus = 1 and is_pos = 1 and pos_profile = %s
		  and timestamp(posting_date, posting_time) >= %s
		""",
		(opening.pos_profile, opening.period_start_date),
		as_dict=True,
	) if frappe.db.has_column('Sales Invoice', 'retail_exchange_ref') else frappe.db.sql(
		"""
		select name, grand_total, is_return, null as retail_exchange_ref
		from `tabSales Invoice`
		where docstatus = 1 and is_pos = 1 and pos_profile = %s
		  and timestamp(posting_date, posting_time) >= %s
		""",
		(opening.pos_profile, opening.period_start_date),
		as_dict=True,
	)
	returns = 0.0
	exchanges = 0.0
	return_count = 0
	exchange_count = 0
	for row in rows:
		if not row.is_return:
			continue
		ref = row.retail_exchange_ref
		paired = bool(ref) and ref != row.name and frappe.db.get_value('Sales Invoice', ref, 'is_return') == 0
		if paired:
			exchanges += abs(flt(row.grand_total))
			exchange_count += 1
		else:
			returns += abs(flt(row.grand_total))
			return_count += 1
	return {
		'returns_total': round(returns, 2),
		'returns_count': return_count,
		'exchanges_total': round(exchanges, 2),
		'exchanges_count': exchange_count,
	}
