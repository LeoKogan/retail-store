"""Receipt helpers for the Retail POS Receipt print formats."""

from __future__ import annotations

import frappe
from frappe.utils import flt, get_datetime


def code128_svg(value: str) -> str:
	"""Inline Code128 SVG for a receipt. Empty string if the barcode cannot be drawn."""
	value = (value or "").strip()
	if not value:
		return ""
	try:
		import io

		from barcode import Code128
		from barcode.writer import SVGWriter

		buf = io.BytesIO()
		Code128(value, writer=SVGWriter()).write(
			buf,
			options={
				"module_width": 0.28,
				"module_height": 12,
				"font_size": 8,
				"text_distance": 3,
				"quiet_zone": 2,
				"write_text": True,
			},
		)
		svg = buf.getvalue().decode("utf-8")
		start = svg.find("<svg")
		return svg[start:] if start >= 0 else svg
	except Exception:
		frappe.log_error(title="Receipt barcode failed")
		return ""


def receipt_logo(company: str | None) -> str:
	"""Embedded logo for the receipt and the gift receipt."""
	from retail_store.branding import resolve_logo

	return resolve_logo(company=company, for_print=True)


def receipt_legal_name(company: str | None) -> str:
	"""Legal name printed under the logo."""
	from retail_store.site_branding import setting

	legal = setting("legal_entity_name")
	if legal:
		return legal
	return (frappe.db.get_value("Company", company, "company_name") or "") if company else ""


def receipt_gst_number(company: str | None) -> str:
	if company:
		tax_id = frappe.db.get_value("Company", company, "tax_id")
		if tax_id:
			return tax_id
	from retail_store.site_branding import setting

	return setting("receipt_gst_number")


def cashier_first_name(user: str | None) -> str:
	"""Cashier's first name from the Employee record, then the User, never the employee ID."""
	if not user:
		return ""
	employee_first = frappe.db.get_value("Employee", {"user_id": user}, "first_name")
	if employee_first:
		return employee_first
	first = frappe.db.get_value("User", user, "first_name")
	if first:
		return first
	full = frappe.db.get_value("User", user, "full_name") or user
	return str(full).split(" ")[0]


def _stamp(doc):
	from zoneinfo import ZoneInfo
	from frappe.utils import get_system_timezone

	stamp = get_datetime(str(doc.posting_date) + " " + str(doc.posting_time or "00:00:00"))
	if stamp.tzinfo is None:
		stamp = stamp.replace(tzinfo=ZoneInfo(get_system_timezone()))
	return stamp.astimezone(ZoneInfo("America/Edmonton"))


def _clock(stamp) -> str:
	hour = stamp.strftime("%I").lstrip("0") or "12"
	return hour + ":" + stamp.strftime("%M") + " " + stamp.strftime("%p")


def _format(stamp) -> str:
	months = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
	return months[stamp.month - 1] + " " + str(stamp.day) + ", " + _clock(stamp)


def receipt_datetime(doc) -> str:
	"""Dec 29, 7:30 PM"""
	return _format(_stamp(doc))


def payment_datetime(doc) -> str:
	"""Dec 29, 7:30 PM"""
	return _format(_stamp(doc))


def is_gift_receipt() -> bool:
	return str(frappe.form_dict.get("gift") or "") in ("1", "true", "yes")


def receipt_tax_label(tax) -> str:
	"""Show the tax name and its rate once, for example 'GST 5%'."""
	import re
	from decimal import Decimal

	description = str(getattr(tax, "description", None) or "").strip()
	if getattr(tax, "charge_type", None) == "Actual":
		return description
	rate = getattr(tax, "rate", None)
	if rate is None or rate == "":
		return description or "Tax"
	value = Decimal(str(rate))
	formatted = format(value, "f")
	if "." in formatted:
		formatted = formatted.rstrip("0").rstrip(".")

	# Strip a repeated rate already included in the stored description.
	name = description
	pattern = r"(?:\s*@\s*|\s*\(\s*|\s*,\s*|\s+-\s+|\s+)(\d+(?:[.,]\d+)?)\s*%?\s*\)?\s*$"
	suffix = re.search(pattern, name)
	while suffix:
		embedded = Decimal(suffix.group(1).replace(",", "."))
		if embedded != value:
			break
		before = name[:suffix.start()].strip()
		if before.startswith("Tax (") and not before.endswith(")"):
			before = before[5:].strip()
		name = before
		suffix = re.search(pattern, name)
	name = re.sub(r"\s*@\s*$", "", name).strip()
	return f"{name or 'Tax'} {formatted}%"
