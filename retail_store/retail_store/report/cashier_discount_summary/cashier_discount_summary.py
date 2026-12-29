"""Daily per-cashier discount totals from submitted POS Invoices."""

import frappe
from frappe.utils import flt

from retail_store.pos.register_discounts import parse_log


def execute(filters=None):
	filters = frappe._dict(filters or {})
	conditions = {"docstatus": 1, "is_return": 0}
	if filters.pos_profile:
		conditions["pos_profile"] = filters.pos_profile
	if filters.from_date and filters.to_date:
		conditions["posting_date"] = ["between", [filters.from_date, filters.to_date]]

	fields = ["name", "owner", "posting_date", "customer_name", "discount_amount", "additional_discount_percentage", "pos_profile"]
	from retail_store.pos.invoice_mode import get_sale_doctype

	doctype = get_sale_doctype()
	conditions["is_pos"] = 1
	meta = frappe.get_meta(doctype)
	if meta.has_field("retail_discount_log"):
		fields += ["retail_discount_log", "retail_discount_applied_by", "retail_pricing_rule"]

	rows = frappe.get_all(doctype, filters=conditions, fields=fields, order_by="posting_date, owner")
	data = []
	for row in rows:
		log = parse_log(row.get("retail_discount_log"))
		if not log and not flt(row.discount_amount) and not flt(row.additional_discount_percentage):
			continue
		user = row.get("retail_discount_applied_by") or row.owner
		if filters.cashier and user != filters.cashier:
			continue
		last = log[-1] if log else {}
		data.append(
			{
				"posting_date": row.posting_date,
				"cashier": user,
				"invoice": row.name,
				"invoice_type": doctype,
				"customer_name": row.customer_name,
				"discount": last.get("title") or row.get("retail_pricing_rule") or (
					f"{flt(row.additional_discount_percentage):g}%" if row.additional_discount_percentage else "Manual"
				),
				"source": last.get("source") or "manual",
				"discount_amount": flt(row.discount_amount),
				"pos_profile": row.pos_profile,
			}
		)

	columns = [
		{"label": "Date", "fieldname": "posting_date", "fieldtype": "Date", "width": 100},
		{"label": "Cashier", "fieldname": "cashier", "fieldtype": "Link", "options": "User", "width": 180},
		{"label": "Invoice", "fieldname": "invoice", "fieldtype": "Dynamic Link", "options": "invoice_type", "width": 140},
		{"label": "Invoice Type", "fieldname": "invoice_type", "fieldtype": "Data", "width": 120},
		{"label": "Customer", "fieldname": "customer_name", "fieldtype": "Data", "width": 160},
		{"label": "Discount", "fieldname": "discount", "fieldtype": "Data", "width": 180},
		{"label": "Source", "fieldname": "source", "fieldtype": "Data", "width": 110},
		{"label": "Amount", "fieldname": "discount_amount", "fieldtype": "Currency", "width": 110},
		{"label": "POS Profile", "fieldname": "pos_profile", "fieldtype": "Link", "options": "POS Profile", "width": 140},
	]
	return columns, data
