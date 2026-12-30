"""Preserve employee commission rates when upgrading earlier Retail releases."""

import hashlib

import frappe

LEGACY_FIELD_DIGEST = "507f234e577418abe31bb9ba5991c82042d9ff505b41c69d0559795abec9227d"


def execute():
	if not frappe.db.table_exists("Employee Info"):
		return
	columns = frappe.db.get_table_columns("Employee Info")
	if "retail_commission_rate" not in columns:
		return
	for column in columns:
		if hashlib.sha256(column.encode("utf-8")).hexdigest() == LEGACY_FIELD_DIGEST:
			from frappe.model.utils.rename_field import rename_field

			rename_field("Employee Info", column, "retail_commission_rate")
			frappe.clear_cache(doctype="Employee Info")
			return
