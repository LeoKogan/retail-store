"""Open and close the POS register by counting bills and coins.

The POS screen calls these instead of ERPNext's plain amount dialog. Every
ERPNext record is still the standard one: a submitted POS Opening Entry on
open, a submitted POS Closing Entry on close. The bill/coin breakdown is kept
beside them in a Register Cash Count, so nothing in ERPNext's own reports
changes.

Permissions: the POS Opening/Closing Entry are inserted and submitted with
the caller's own permissions, exactly as the standard screens do. Only the
Register Cash Count is written with ignore_permissions, because cashiers do
not need (and should not have) write access to it.

Totals are always worked out here from the counts; any total the browser
shows is only a preview.
"""

from __future__ import annotations

import frappe
from frappe import _
from frappe.utils import flt, get_datetime

from retail_store.pos.denominations import (
	CountError,
	denominations_for_client,
	parse_counts,
	to_amount,
	total_cents,
)

SUPPORTED_COUNT_CURRENCY = "CAD"


def _check_profile(pos_profile: str):
	from erpnext.selling.page.point_of_sale.point_of_sale import check_pos_profile_access

	if not pos_profile:
		frappe.throw(_("Choose a POS Profile."))
	check_pos_profile_access(pos_profile)


def _profile_modes(pos_profile: str) -> list[dict]:
	"""Payment methods on the profile, in profile order, each tagged cash or not."""
	rows = frappe.get_all(
		"POS Payment Method",
		filters={"parent": pos_profile, "parenttype": "POS Profile"},
		fields=["mode_of_payment", "default"],
		order_by="idx asc",
	)
	seen = set()
	modes = []
	for row in rows:
		if not row.mode_of_payment or row.mode_of_payment in seen:
			continue
		seen.add(row.mode_of_payment)
		mode_type = frappe.db.get_value("Mode of Payment", row.mode_of_payment, "type")
		modes.append(
			{
				"mode_of_payment": row.mode_of_payment,
				"type": mode_type,
				"is_cash": _is_drawer_cash(row.mode_of_payment, mode_type),
				"default": row.default,
			}
		)
	return modes


def _is_drawer_cash(mode_of_payment: str, mode_type: str | None) -> bool:
	"""Cash that sits in the drawer and gets counted.

	Bookkeeping modes such as "Cash Rounding" are type Cash in ERPNext but hold no
	bills or coins, so they get no count block of their own. Neither does a cheque.
	"""
	from retail_store.pos.pay_buttons import is_cheque

	return mode_type == "Cash" and not is_cheque(mode_of_payment) and "rounding" not in (mode_of_payment or "").lower()


def _company_currency(company: str) -> str:
	return frappe.get_cached_value("Company", company, "default_currency")


def _parse(counts, label):
	try:
		return parse_counts(counts)
	except CountError as e:
		frappe.throw(_("{0}: {1}").format(label, str(e)), title=_("Check the count"))


def _record_count(
	*,
	count_type,
	opening,
	mode_of_payment,
	lines,
	counted_amount,
	expected_amount=None,
	difference=None,
	closing_entry=None,
	notes=None,
):
	doc = frappe.get_doc(
		{
			"doctype": "Register Cash Count",
			"count_type": count_type,
			"pos_profile": opening.pos_profile,
			"company": opening.company,
			"user": frappe.session.user,
			"counted_at": get_datetime(),
			"mode_of_payment": mode_of_payment,
			"pos_opening_entry": opening.name,
			"pos_closing_entry": closing_entry,
			"counted_amount": counted_amount,
			"expected_amount": expected_amount,
			"difference": difference,
			"notes": notes,
			"lines": [
				{
					"denomination": line["label"],
					"face_value": to_amount(line["value_cents"]),
					"count": line["count"],
					"amount": to_amount(line["amount_cents"]),
				}
				for line in (lines or [])
			],
		}
	)
	doc.flags.ignore_permissions = True
	doc.insert()
	return doc.name


@frappe.whitelist()
def list_pos_profiles(company: str | None = None) -> list[str]:
	"""Profiles this user may open, using ERPNext's own rules for the picker."""
	from erpnext.accounts.doctype.pos_profile.pos_profile import pos_profile_query

	company = company or frappe.defaults.get_user_default("company")
	rows = pos_profile_query("POS Profile", "", "name", 0, 50, {"company": company}) or []
	return [r[0] for r in rows]


@frappe.whitelist()
def get_register_context(pos_profile: str) -> dict:
	"""What the open/close screen needs to draw itself for this profile."""
	_check_profile(pos_profile)
	company = frappe.db.get_value("POS Profile", pos_profile, "company")
	currency = _company_currency(company)
	return {
		"pos_profile": pos_profile,
		"company": company,
		"currency": currency,
		"modes": _profile_modes(pos_profile),
		# Other currencies fall back to typing one cash amount.
		"denominations": denominations_for_client() if currency == SUPPORTED_COUNT_CURRENCY else [],
	}


@frappe.whitelist(methods=["POST"])
def open_register(pos_profile: str, company: str, cash_counts=None, cash_amounts=None, denomination_details=None) -> dict:
	"""Count the float and submit a standard POS Opening Entry.

	cash_counts:  {mode_of_payment: {denomination_key: count}} for counted cash.
	cash_amounts: {mode_of_payment: amount} for cash typed as one figure
	              (only used where the currency has no denomination list).
	Non-cash modes open at 0, as they do in ERPNext's own dialog.
	"""
	from erpnext.selling.page.point_of_sale.point_of_sale import create_opening_voucher

	_check_profile(pos_profile)
	cash_counts = frappe.parse_json(cash_counts) or {}
	cash_amounts = frappe.parse_json(cash_amounts) or {}

	modes = _profile_modes(pos_profile)
	if not modes:
		frappe.throw(_("POS Profile {0} has no payment methods.").format(frappe.bold(pos_profile)))

	balance_details = []
	counted = {}
	for mode in modes:
		name = mode["mode_of_payment"]
		amount = 0.0
		if mode["is_cash"]:
			if name in cash_counts:
				lines = _parse(cash_counts[name], name)
				amount = to_amount(total_cents(lines))
				counted[name] = (lines, amount)
			elif name in cash_amounts:
				amount = flt(cash_amounts[name], 2)
				if amount < 0:
					frappe.throw(_("{0}: the opening amount cannot be negative.").format(name))
				counted[name] = (None, amount)
		balance_details.append({"mode_of_payment": name, "opening_amount": amount})

	opening = create_opening_voucher(pos_profile, company, frappe.as_json(balance_details))
	opening_doc = frappe._dict(opening)

	for name, (lines, amount) in counted.items():
		if lines is None and denomination_details is not None:
			from retail_store.pos.register_slip import supplemental_details

			lines = supplemental_details(denomination_details, amount)
		_record_count(
			count_type="Opening",
			opening=opening_doc,
			mode_of_payment=name,
			lines=lines,
			counted_amount=amount,
		)

	return opening


def _load_open_entry(pos_opening_entry: str):
	opening = frappe.get_doc("POS Opening Entry", pos_opening_entry)
	if opening.docstatus != 1 or opening.status != "Open":
		frappe.throw(_("This register is not open any more. Refresh the page."), title=_("Already closed"))
	if opening.user != frappe.session.user:
		# Closing someone else's register is a manager job: same rule as the form.
		frappe.has_permission("POS Closing Entry", "submit", throw=True)
	return opening


@frappe.whitelist()
def get_closing_context(pos_opening_entry: str) -> dict:
	"""Profile, modes and denominations for the close screen.

	Expected amounts are deliberately left out: the cashier counts blind and
	sees over/short only after submitting.
	"""
	opening = _load_open_entry(pos_opening_entry)
	context = get_register_context(opening.pos_profile)
	opened_modes = {d.mode_of_payment for d in opening.balance_details}
	known = {m["mode_of_payment"] for m in context["modes"]}
	# A cash mode that was opened but later removed from the profile still
	# has a float in the drawer: keep it on the close screen.
	for name in sorted(opened_modes - known):
		mode_type = frappe.db.get_value("Mode of Payment", name, "type")
		context["modes"].append(
			{"mode_of_payment": name, "type": mode_type, "is_cash": _is_drawer_cash(name, mode_type), "default": 0}
		)
	context.update(
		{
			"pos_opening_entry": opening.name,
			"period_start_date": opening.period_start_date,
			"user": opening.user,
		}
	)
	return context


@frappe.whitelist(methods=["POST"])
def close_register(
	pos_opening_entry: str, cash_counts=None, cash_amounts=None, other_amounts=None, notes=None, denomination_details=None
) -> dict:
	"""Build, fill and submit the standard POS Closing Entry from the counts.

	cash_counts / cash_amounts: as for open_register.
	other_amounts: {mode_of_payment: amount} for card etc. A mode left out
	(or blank) closes at the system's expected figure, i.e. no difference.
	"""
	from retail_store.pos.shared_closing import make_closing_entry

	opening = _load_open_entry(pos_opening_entry)
	from retail_store.pos.helcim_close_check import enforce_close

	# Check before creating the closing entry: Helcim rechecks commit their audit records.
	enforce_close(opening)
	cash_counts = frappe.parse_json(cash_counts) or {}
	cash_amounts = frappe.parse_json(cash_amounts) or {}
	other_amounts = frappe.parse_json(other_amounts) or {}
	notes = (notes or "").strip() or None

	closing = make_closing_entry(opening)

	# make_closing_entry gives sales per mode with opening 0.
	# Add the float, as the POS Closing Entry form does when it loads.
	rows = {row.mode_of_payment: row for row in closing.payment_reconciliation}
	for detail in opening.balance_details:
		row = rows.get(detail.mode_of_payment)
		if row is None:
			row = closing.append(
				"payment_reconciliation",
				{"mode_of_payment": detail.mode_of_payment, "opening_amount": 0, "expected_amount": 0},
			)
			rows[detail.mode_of_payment] = row
		row.opening_amount = flt(detail.opening_amount)
		row.expected_amount = flt(row.expected_amount) + flt(detail.opening_amount)

	# Only the register's own cash methods can be counted.
	cash_modes = {m["mode_of_payment"] for m in _profile_modes(opening.pos_profile) if m["is_cash"]}
	for detail in opening.balance_details:
		if frappe.db.get_value("Mode of Payment", detail.mode_of_payment, "type") == "Cash":
			cash_modes.add(detail.mode_of_payment)
	unknown = sorted((set(cash_counts) | set(cash_amounts)) - cash_modes)
	if unknown:
		frappe.throw(_("Not a cash payment method of this register: {0}").format(", ".join(unknown)))

	counted_cash = {}
	for name in set(cash_counts) | set(cash_amounts):
		if name in cash_counts:
			lines = _parse(cash_counts[name], name)
			amount = to_amount(total_cents(lines))
		else:
			lines = None
			amount = flt(cash_amounts[name], 2)
			if amount < 0:
				frappe.throw(_("{0}: the counted amount cannot be negative.").format(name))
		counted_cash[name] = (lines, amount)
		if name not in rows:
			rows[name] = closing.append(
				"payment_reconciliation",
				{"mode_of_payment": name, "opening_amount": 0, "expected_amount": 0},
			)

	for name, row in rows.items():
		row.expected_amount = flt(row.expected_amount, 2)
		if name in counted_cash:
			row.closing_amount = counted_cash[name][1]
		elif other_amounts.get(name) not in (None, ""):
			row.closing_amount = flt(other_amounts[name], 2)
		else:
			row.closing_amount = row.expected_amount
		row.difference = flt(row.closing_amount - row.expected_amount, 2)

	closing.flags.retail_close_card_checked = True
	closing.insert()

	for name, (lines, amount) in counted_cash.items():
		row = rows[name]
		if lines is None and denomination_details is not None:
			from retail_store.pos.register_slip import supplemental_details

			lines = supplemental_details(denomination_details, amount)
		_record_count(
			count_type="Closing",
			opening=opening,
			mode_of_payment=name,
			lines=lines,
			counted_amount=amount,
			expected_amount=row.expected_amount,
			difference=row.difference,
			closing_entry=closing.name,
			notes=notes,
		)

	# Submit after the counts are saved. ERPNext commits while it submits, so a
	# count that failed after this would be lost with the register already closed.
	closing.submit()

	if notes:
		closing.add_comment("Comment", _("Cashier note: {0}").format(frappe.utils.escape_html(notes)))

	try:
		from retail_store.pos.register_slip import schedule_discrepancy

		schedule_discrepancy(closing)
	except Exception:
		frappe.log_error(title="Register discrepancy notification failed", message=frappe.get_traceback())

	result = {
		"pos_closing_entry": closing.name,
		"status": closing.status,
		"currency": _company_currency(opening.company),
		"grand_total": closing.grand_total,
		"till_cash_net_movement": flt(closing.get("till_cash_net_movement"), 2),
		"till_cash_movements_summary": closing.get("till_cash_movements_summary") or "",
		"rows": [
			{
				"mode_of_payment": row.mode_of_payment,
				"is_cash": row.mode_of_payment in counted_cash,
				"opening_amount": row.opening_amount,
				"expected_amount": row.expected_amount,
				"closing_amount": row.closing_amount,
				"difference": row.difference,
			}
			for row in closing.payment_reconciliation
		],
	}

	from retail_store.pos.blind_cash import filter_closing, is_blind

	return filter_closing(result) if is_blind() else result
