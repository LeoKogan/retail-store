"""Selling on the web register when the store has no stock left.

The register warns and the sale goes through: the product is in the customer's hands, so the
count is what is wrong. ERPNext refuses such a sale unless Stock Settings > Allow Negative Stock
is on, which would also let transfers and every other document take stock that isn't there. So
that setting is left alone, and only these may leave a product below zero:

- a sale of the web register
- stock that comes in. ERPNext refuses a delivery of 1 when the store is at -3, because it
  would still be at -2.
- a stock count that puts such a product right. ERPNext refuses that too.

Products with batches or serial numbers keep ERPNext's checks: a sale has to name a batch or
number that is in the store.
"""

from __future__ import annotations

import frappe
from frappe.utils import cint, flt


def stock_left(item_codes, warehouse: str | None) -> dict:
	"""{SKU in lower case: quantity in the warehouse}, for products that ERPNext counts."""
	codes = list({code for code in item_codes if code})
	if not codes or not warehouse:
		return {}
	counted = frappe.get_all("Item", filters={"name": ["in", codes], "is_stock_item": 1}, pluck="name")
	left = {code.lower(): 0.0 for code in counted}
	if counted:
		for row in frappe.get_all(
			"Bin", filters={"item_code": ["in", counted], "warehouse": warehouse}, fields=["item_code", "actual_qty"]
		):
			left[row.item_code.lower()] = flt(row.actual_qty)
	return left


def with_stock_left(payload: dict, warehouse: str | None) -> dict:
	"""The sale for the cashier's page. The customer display gets it without these numbers."""
	rows = payload.get("items") or []
	left = stock_left([row["item_code"] for row in rows], warehouse)
	return {**payload, "items": [{**row, "stock_left": left.get(row["item_code"].lower())} for row in rows]}


def is_register_sale(doc) -> bool:
	return doc.doctype == "Sales Invoice" and bool(cint(doc.get("retail_web_register"))) and not cint(doc.get("is_return"))


def before_submit_invoice(doc, method=None) -> None:
	"""A product that never had a cost can't be valued, and ERPNext refuses it below zero. Sell it at no cost."""
	if not (is_register_sale(doc) and cint(doc.get("update_stock"))):
		return
	from erpnext.stock.stock_ledger import get_valuation_rate

	for row in [*doc.items, *(doc.get("packed_items") or [])]:
		if not row.warehouse or not row.meta.has_field("allow_zero_valuation_rate"):
			continue
		if not frappe.get_cached_value("Item", row.item_code, "is_stock_item"):
			continue
		if not get_valuation_rate(
			row.item_code, row.warehouse, doc.doctype, doc.name,
			currency=frappe.get_cached_value("Company", doc.company, "default_currency"),
			company=doc.company, raise_error_if_no_rate=False,
		):
			row.allow_zero_valuation_rate = 1


class BelowZeroMixin:
	"""Added to the documents that move a store's stock (extend_doctype_class in hooks.py)."""

	def make_sl_entries(self, sl_entries, allow_negative_stock=False, via_landed_cost_voucher=False):
		def post(entries, allow):
			super(BelowZeroMixin, self).make_sl_entries(
				entries, allow_negative_stock=allow, via_landed_cost_voucher=via_landed_cost_voucher
			)

		if allow_negative_stock or not sl_entries:
			return post(sl_entries, allow_negative_stock)
		if self.doctype != "Stock Reconciliation" and all(_comes_in(entry) for entry in sl_entries):
			return post(sl_entries, True)
		if cint(self.docstatus) != 1:
			return post(sl_entries, False)
		if self.doctype == "Stock Reconciliation":
			allowed = [not _is_tracked(entry) and _is_below_zero(entry) for entry in sl_entries]
		elif is_register_sale(self):
			allowed = [not _is_tracked(entry) for entry in sl_entries]
		else:
			return post(sl_entries, False)
		for allow in (True, False):
			entries = [entry for entry, ok in zip(sl_entries, allowed) if ok == allow]
			if entries:
				post(entries, allow)


def _comes_in(entry) -> bool:
	qty = flt(entry.get("actual_qty"))
	# On cancelling, ERPNext turns the quantity around after this.
	return (-qty if cint(entry.get("is_cancelled")) else qty) >= 0


def _is_below_zero(entry) -> bool:
	return bool(
		frappe.db.exists(
			"Bin",
			{"item_code": entry.get("item_code"), "warehouse": entry.get("warehouse"), "actual_qty": ["<", 0]},
		)
	)


def _is_tracked(entry) -> bool:
	item = frappe.get_cached_value("Item", entry.get("item_code"), ["has_batch_no", "has_serial_no"], as_dict=True)
	return bool(item and (item.has_batch_no or item.has_serial_no))
