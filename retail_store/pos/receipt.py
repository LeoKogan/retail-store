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


def receipt_logo(company: str | None) -> str | None:
	"""Company logo URL, if the company has one. Otherwise the receipt prints CRAFTED."""
	if not company:
		return None
	return frappe.db.get_value("Company", company, "company_logo") or None


def receipt_legal_name(company: str | None) -> str:
	"""Legal name printed under the logo."""
	return "2624691 ALBERTA LTD"


def receipt_gst_number(company: str | None) -> str:
	if company:
		tax_id = frappe.db.get_value("Company", company, "tax_id")
		if tax_id:
			return tax_id
	return "728699950RC0001"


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
	return get_datetime(str(doc.posting_date) + " " + str(doc.posting_time or "00:00:00"))


def _clock(stamp) -> str:
	hour = stamp.strftime("%I").lstrip("0") or "12"
	return hour + ":" + stamp.strftime("%M") + stamp.strftime("%p").lower()


def receipt_datetime(doc) -> str:
	"""29 Dec 2026 3:46pm"""
	stamp = _stamp(doc)
	return stamp.strftime("%d %b %Y") + " " + _clock(stamp)


def payment_datetime(doc) -> str:
	"""Tue, 29 Dec 26 3:46pm"""
	stamp = _stamp(doc)
	return stamp.strftime("%a, %d %b %y") + " " + _clock(stamp)


def is_gift_receipt() -> bool:
	return str(frappe.form_dict.get("gift") or "") in ("1", "true", "yes")
