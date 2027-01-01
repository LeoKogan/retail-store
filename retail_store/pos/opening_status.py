"""Whether the web register's opening allows sales, using ERPNext's own validation."""

from __future__ import annotations

from datetime import datetime, time, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import frappe
from frappe import _
from frappe.utils import getdate, now_datetime


class OutdatedOpeningError(frappe.ValidationError):
	pass


def _clock() -> dict:
	zone_name = frappe.utils.get_system_timezone()
	now = now_datetime()
	zone = ZoneInfo(zone_name)
	tomorrow = datetime.combine(now.date() + timedelta(days=1), time.min, tzinfo=zone)
	current = now.replace(tzinfo=zone)
	return {
		"today": str(now.date()),
		"time_zone": zone_name,
		"ms_to_midnight": max(0, int((tomorrow.timestamp() - current.timestamp()) * 1000)),
	}


def opening_status(shift, pos_profile: str | None) -> dict:
	"""Status of the shared opening. The date rule is ERPNext's Sales Invoice validation."""
	result = {
		"status": "missing",
		"blocked": False,
		"pos_profile": pos_profile,
		"opening": None,
		"period_start_date": None,
		"message": _("Open the register before selling."),
		"can_close": False,
		"can_open": False,
		**_clock(),
	}
	if pos_profile:
		result["can_open"] = bool(
			frappe.has_permission("POS Opening Entry", "create")
			and frappe.has_permission("POS Opening Entry", "submit")
		)
	if shift and pos_profile and shift.get("pos_profile") != pos_profile:
		shift = None
	if not shift:
		if pos_profile and frappe.db.exists(
			"POS Opening Entry", {"pos_profile": pos_profile, "docstatus": 1, "status": "Closed"}
		):
			result.update(status="closed", message=_("This register is closed. Open a new register before selling."))
		return result

	start = shift.get("period_start_date")
	result.update(
		status="ok",
		opening=shift.get("name"),
		period_start_date=str(start) if start else None,
		message="",
		can_close=bool(
			shift.get("user") == frappe.session.user
			or frappe.has_permission("POS Closing Entry", "submit")
		),
	)

	from erpnext.accounts.doctype.sales_invoice.sales_invoice import SalesInvoice

	# The web register posts current sales without a manual posting time.
	probe = SimpleNamespace(pos_profile=shift.get("pos_profile"), set_posting_time=0)
	muted = frappe.flags.mute_messages
	frappe.flags.mute_messages = True
	try:
		SalesInvoice.validate_pos_opening_entry(probe)
	except frappe.ValidationError as error:
		if getdate(start) != getdate():
			date_format = (
				frappe.db.get_single_value("System Settings", "date_format") or "yyyy-mm-dd"
			)
			shown = getdate(start).isoformat()
			year, month, day = shown.split("-")
			shown = date_format.replace("yyyy", year).replace("mm", month).replace("dd", day)
			message = _(
				"This register was opened on {0} and must be closed before selling. Close register, then open a new one"
			).format(shown)
			result.update(status="outdated", blocked=True, message=message)
		else:
			result.update(status="invalid", blocked=True, message=frappe.utils.strip_html(str(error)))
	finally:
		frappe.flags.mute_messages = muted
	return result


def _current(pos_profile: str | None):
	from retail_store.pos.register import _open_shift, _preferred_profile

	shift = _open_shift(pos_profile=pos_profile)
	if not pos_profile:
		if shift:
			pos_profile = shift.get("pos_profile")
		else:
			from retail_store.pos.cash import list_pos_profiles

			pos_profile = _preferred_profile(list_pos_profiles(), None)
	return shift, pos_profile


@frappe.whitelist()
def get_opening_status(pos_profile: str | None = None) -> dict:
	from retail_store.pos.access import check_profile, require_till

	require_till()
	if pos_profile:
		check_profile(pos_profile)
	shift, pos_profile = _current(pos_profile)
	return opening_status(shift, pos_profile)


def menu_register_is_open() -> bool:
	"""Cheap status for the staff menu: the same shared register, only while today's opening is usable."""
	from retail_store.pos.register import _open_shift

	shift = _open_shift()
	if not shift or not shift.get("pos_profile") or not shift.get("period_start_date"):
		return False
	opening = frappe.db.get_value(
		"POS Opening Entry", shift.get("name"),
		["docstatus", "status", "pos_profile", "pos_closing_entry"], as_dict=True,
	)
	if (
		not opening or opening.get("docstatus") != 1 or opening.get("status") != "Open"
		or opening.get("pos_closing_entry") or opening.get("pos_profile") != shift.get("pos_profile")
	):
		return False
	if getdate(shift.get("period_start_date")) != getdate(now_datetime()):
		return False
	if frappe.db.exists("POS Closing Entry", {"pos_opening_entry": shift.get("name"), "docstatus": 1}):
		return False

	# Use the same ERPNext validation as the register for today's opening.
	from erpnext.accounts.doctype.sales_invoice.sales_invoice import SalesInvoice

	probe = SimpleNamespace(pos_profile=shift.get("pos_profile"), set_posting_time=0)
	muted = frappe.flags.mute_messages
	frappe.flags.mute_messages = True
	try:
		SalesInvoice.validate_pos_opening_entry(probe)
	except frappe.ValidationError:
		return False
	finally:
		frappe.flags.mute_messages = muted
	return True


def require_current_opening(pos_profile: str | None, shift=None, shift_loaded: bool = False):
	"""Refuse register actions on an outdated opening. Each endpoint keeps its existing missing-opening rule."""
	if not pos_profile:
		return
	if not shift_loaded:
		from retail_store.pos.register import _open_shift

		shift = _open_shift(pos_profile=pos_profile)
	if not shift or shift.get("pos_profile") != pos_profile:
		return

	from erpnext.accounts.doctype.sales_invoice.sales_invoice import SalesInvoice

	probe = SimpleNamespace(pos_profile=pos_profile, set_posting_time=0)
	muted = frappe.flags.mute_messages
	frappe.flags.mute_messages = True
	try:
		SalesInvoice.validate_pos_opening_entry(probe)
	except frappe.ValidationError:
		# Build the full status only on refusal, to keep successful sales cheap.
		frappe.flags.mute_messages = muted
		status = opening_status(shift, pos_profile)
	else:
		return
	finally:
		frappe.flags.mute_messages = muted

	if status["status"] == "outdated":
		frappe.throw(status["message"], OutdatedOpeningError, title=_("Outdated POS Opening Entry"))
	if status["blocked"]:
		frappe.throw(status["message"])
