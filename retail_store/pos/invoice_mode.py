"""Which document the till writes, from POS Settings.

ERPNext v16 POS Settings > Invoice Type Created via POS Screen is either
Sales Invoice (the v16 default) or POS Invoice.

Sales Invoice mode: each sale is a Sales Invoice with is_pos, update_stock,
the POS Profile, and is_created_using_pos. Core POS finds the open POS
Opening Entry for that profile. On close, the POS Closing Entry lists those
Sales Invoices and sets pos_closing_entry. Nothing is consolidated.

POS Invoice mode: each sale is a POS Invoice. Closing consolidates them into
a Sales Invoice, which is the existing behaviour.
"""

from __future__ import annotations

SALES_INVOICE = "Sales Invoice"
POS_INVOICE = "POS Invoice"


def normalize_invoice_type(value: str | None) -> str:
	if (value or "").strip() == POS_INVOICE:
		return POS_INVOICE
	# v16 default, and the safe choice when the setting is empty.
	return SALES_INVOICE


def sale_doctype(invoice_type: str | None = None) -> str:
	return POS_INVOICE if normalize_invoice_type(invoice_type) == POS_INVOICE else SALES_INVOICE


def item_doctype(doctype: str) -> str:
	return "POS Invoice Item" if doctype == POS_INVOICE else "Sales Invoice Item"


def uses_sales_invoice(invoice_type: str | None = None) -> bool:
	return sale_doctype(invoice_type) == SALES_INVOICE


def get_invoice_type() -> str:
	import frappe

	return normalize_invoice_type(frappe.db.get_single_value("POS Settings", "invoice_type"))


def get_sale_doctype() -> str:
	return sale_doctype(get_invoice_type())


def mark_pos_sale(doc, opening_name: str | None = None) -> None:
	"""Fields v16 core POS sets on a till sale."""
	doc.is_pos = 1
	doc.update_stock = 1
	if doc.doctype == SALES_INVOICE and doc.meta.has_field("is_created_using_pos"):
		doc.is_created_using_pos = 1
	if opening_name and doc.meta.has_field("retail_opening_entry"):
		doc.retail_opening_entry = opening_name
