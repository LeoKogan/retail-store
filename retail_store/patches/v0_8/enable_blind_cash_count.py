"""Turn on Blind Cash Count for existing sites."""

import frappe


def execute():
	stored = frappe.db.sql(
		"select value from `tabSingles` where doctype=%s and field=%s",
		("Retail Store Settings", "blind_cash_count"),
	)
	if stored and stored[0][0] not in (None, ""):
		return
	frappe.db.set_single_value("Retail Store Settings", "blind_cash_count", 1, update_modified=False)
	frappe.clear_document_cache("Retail Store Settings", "Retail Store Settings")
