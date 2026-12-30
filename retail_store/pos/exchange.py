"""Exchange-style returns for the web register.

A return is a credit note (is_return, return_against). An exchange is that
credit note plus a new Sales Invoice for the new items. The credit applied to
the new sale is posted through the Exchange Clearing payment mode, matching
the imported External POS exchanges: the return carries a negative Exchange
Clearing payment and the new sale carries the matching positive payment.
Only the difference is paid or refunded.
"""

from __future__ import annotations

import frappe
from frappe.utils import cint, flt

from retail_store.pos.access import require_till

EXCHANGE_MODE = "Exchange Clearing"


def exchange_account_for(company: str) -> str:
	"""Exchange Clearing account of this company, named with the company abbreviation."""
	found = frappe.db.get_value("Account", {"company": company, "account_name": "Exchange Clearing", "is_group": 0}, "name")
	if found:
		return found
	abbr = frappe.db.get_value("Company", company, "abbr") or ""
	return "Exchange Clearing - " + abbr if abbr else "Exchange Clearing"


def _bank_parent(company: str) -> str:
	abbr = frappe.db.get_value("Company", company, "abbr") or ""
	named = "Bank Accounts - " + abbr if abbr else ""
	if named and frappe.db.exists("Account", named):
		return named
	parent = frappe.db.get_value(
		"Account",
		{"company": company, "is_group": 1, "account_type": "Bank"},
		"name",
	)
	if parent:
		return parent
	parent = frappe.db.get_value("Account", {"company": company, "is_group": 1, "root_type": "Asset", "account_name": ["like", "%Bank%"]}, "name")
	if not parent:
		frappe.throw("No bank account group was found for {0}, so Exchange Clearing cannot be created.".format(company))
	return parent


def ensure_exchange_clearing(company: str | None = None) -> str:
	if not company:
		company = frappe.db.get_single_value("Global Defaults", "default_company")
	if not company:
		companies = frappe.get_all("Company", pluck="name", limit=2)
		if len(companies) != 1:
			frappe.throw("Choose a company before setting up Exchange Clearing.")
		company = companies[0]
	account = exchange_account_for(company)
	if not frappe.db.exists("Account", account):
		parent = _bank_parent(company)
		acc = frappe.get_doc(
			{
				"doctype": "Account",
				"account_name": "Exchange Clearing",
				"parent_account": parent,
				"company": company,
				"account_type": "Bank",
				"root_type": "Asset",
				"is_group": 0,
			}
		)
		acc.insert(ignore_permissions=True)
	if not frappe.db.exists("Mode of Payment", EXCHANGE_MODE):
		mop = frappe.get_doc({"doctype": "Mode of Payment", "mode_of_payment": EXCHANGE_MODE, "type": "General", "enabled": 1})
		mop.insert(ignore_permissions=True)
	existing = frappe.db.exists("Mode of Payment Account", {"parent": EXCHANGE_MODE, "company": company})
	if not existing:
		mop = frappe.get_doc("Mode of Payment", EXCHANGE_MODE)
		mop.append("accounts", {"company": company, "default_account": account})
		mop.save(ignore_permissions=True)
	else:
		frappe.db.set_value("Mode of Payment Account", existing, "default_account", account)
	return EXCHANGE_MODE


def ensure_exchange_field() -> None:
	if frappe.db.exists("Custom Field", {"dt": "Sales Invoice", "fieldname": "retail_exchange_ref"}):
		return
	frappe.get_doc(
		{
			"doctype": "Custom Field",
			"dt": "Sales Invoice",
			"fieldname": "retail_exchange_ref",
			"label": "Exchange Ref",
			"fieldtype": "Data",
			"insert_after": "return_against",
			"read_only": 1,
		}
	).insert(ignore_permissions=True)
	frappe.clear_cache(doctype="Sales Invoice")


def _returned_qty(doctype: str, original: str, item_code: str) -> float:
	returns = frappe.get_all(doctype, filters={"return_against": original, "docstatus": 1, "is_return": 1}, pluck="name")
	if not returns:
		return 0
	total = 0
	for row in frappe.get_all(doctype + " Item", filters={"parent": ["in", returns], "item_code": item_code}, fields=["qty"]):
		total += abs(flt(row.qty))
	return total


@frappe.whitelist()
def get_return_source(doctype: str, name: str) -> dict:
	require_till()
	doc = frappe.get_doc(doctype, name)
	from retail_store.pos.register import return_block_reason, _is_fully_returned

	if not doc.get("is_backfilled_sale"):
		reason = return_block_reason(is_return=doc.get("is_return"), grand_total=doc.get("grand_total"), fully_returned=_is_fully_returned(doc))
		if reason:
			frappe.throw(reason)
	lines = []
	for row in doc.items:
		sold = abs(flt(row.qty))
		left = sold - _returned_qty(doctype, name, row.item_code)
		lines.append(
			{
				"item_code": row.item_code,
				"item_name": row.item_name,
				"qty": sold,
				"returnable_qty": max(left, 0),
				"rate": row.rate,
				"discount_percentage": row.discount_percentage,
			}
		)
	payments = [{"mode_of_payment": p.mode_of_payment, "amount": p.amount} for p in doc.payments if flt(p.amount)]
	return {
		"doctype": doc.doctype,
		"name": doc.name,
		"customer": doc.customer,
		"customer_name": doc.customer_name,
		"items": lines,
		"payments": payments,
		"grand_total": doc.grand_total,
	}


def _make_return(original_name: str, lines: list[dict]):
	from erpnext.accounts.doctype.sales_invoice.sales_invoice import make_sales_return

	ret = make_sales_return(original_name)
	wanted = {row["item_code"]: abs(flt(row.get("qty"))) for row in lines}
	kept = []
	for row in ret.items:
		qty = wanted.get(row.item_code)
		if not qty:
			continue
		row.qty = -abs(qty)
		kept.append(row)
	if not kept:
		frappe.throw("Choose at least one item to return.")
	ret.items = kept
	ret.is_pos = 1
	ret.update_stock = 1
	if ret.meta.has_field("is_created_using_pos"):
		ret.is_created_using_pos = 1
	ret.payments = []
	ret.run_method("calculate_taxes_and_totals")
	return ret


def _pay(doc, mode: str, amount: float) -> None:
	if not mode or not flt(amount):
		return
	doc.append("payments", {"mode_of_payment": mode, "amount": flt(amount, 2)})


@frappe.whitelist(methods=["POST"])
def submit_exchange(original_doctype: str, original_name: str, return_items=None, new_items=None, pos_profile: str | None = None, refund_mode: str | None = None, collect_mode: str | None = None, collect_amount=None) -> dict:
	"""Submit a return, and a new sale when new items are included, netted through Exchange Clearing."""
	require_till()
	from retail_store.pos.register import require_open_register, _build_invoice, return_block_reason, _is_fully_returned

	return_items = frappe.parse_json(return_items) if isinstance(return_items, str) else (return_items or [])
	new_items = frappe.parse_json(new_items) if isinstance(new_items, str) else (new_items or [])
	original = frappe.get_doc(original_doctype, original_name)
	if not original.get("is_backfilled_sale"):
		reason = return_block_reason(
			is_return=original.get("is_return"),
			grand_total=original.get("grand_total"),
			fully_returned=_is_fully_returned(original),
		)
		if reason:
			frappe.throw(reason)
	for row in return_items:
		left = abs(flt(frappe.db.get_value(original_doctype + " Item", {"parent": original_name, "item_code": row["item_code"]}, "qty"))) - _returned_qty(original_doctype, original_name, row["item_code"])
		if abs(flt(row.get("qty"))) - left > 1e-6:
			frappe.throw("Cannot return more than the quantity still returnable for {0}.".format(row["item_code"]))

	pos_profile = pos_profile or original.pos_profile
	require_open_register(pos_profile, {})
	ensure_exchange_clearing(original.company)
	ensure_exchange_field()

	ret = _make_return(original_name, return_items)
	ret.pos_profile = pos_profile
	from retail_store.pos.invoice_mode import mark_pos_sale
	from retail_store.pos.register import _opening_name

	mark_pos_sale(ret, _opening_name(pos_profile))
	credit = abs(flt(ret.rounded_total or ret.grand_total))

	sale = None
	new_total = 0.0
	if new_items:
		sale = _build_invoice(
			{
				"pos_profile": pos_profile,
				"customer": original.customer,
				"items": new_items,
			}
		)
		sale.customer = original.customer
		sale.is_pos = 1
		sale.update_stock = 1
		new_total = flt(sale.rounded_total or sale.grand_total)

	applied = min(credit, new_total) if sale else 0.0
	refund = flt(credit - applied, 2)
	collect = flt(new_total - applied, 2)

	original_mode = next((p.mode_of_payment for p in original.payments if flt(p.amount) and p.mode_of_payment != EXCHANGE_MODE), "Cash")
	if refund > 0.009:
		mode = refund_mode or original_mode
		if mode == EXCHANGE_MODE:
			mode = original_mode
		_pay(ret, EXCHANGE_MODE, -applied)
		_pay(ret, mode, -refund)
	else:
		_pay(ret, EXCHANGE_MODE, -credit)

	ret.insert(ignore_permissions=True)
	ret.submit()

	sale_name = None
	if sale:
		_pay(sale, EXCHANGE_MODE, applied)
		if collect > 0.009:
			_pay(sale, collect_mode or "Cash", collect if collect_amount is None else flt(collect_amount))
		sale.insert(ignore_permissions=True)
		sale.submit()
		sale_name = sale.name

	ref = ret.name if not sale_name else ret.name + " / " + sale_name
	if ret.meta.has_field("retail_exchange_ref"):
		frappe.db.set_value(ret.doctype, ret.name, "retail_exchange_ref", sale_name or original_name, update_modified=False)
	if sale and sale.meta.has_field("retail_exchange_ref"):
		frappe.db.set_value(sale.doctype, sale.name, "retail_exchange_ref", ret.name, update_modified=False)

	return {
		"return_invoice": ret.name,
		"sale_invoice": sale_name,
		"credit": credit,
		"new_total": new_total,
		"applied": applied,
		"refund": refund,
		"collect": collect,
		"exchange_ref": ref,
		"docstatus": ret.docstatus,
	}


def split_exchange(credit, new_total):
	credit = abs(float(credit or 0))
	new_total = abs(float(new_total or 0))
	applied = min(credit, new_total)
	return round(applied, 2), round(credit - applied, 2), round(new_total - applied, 2)
