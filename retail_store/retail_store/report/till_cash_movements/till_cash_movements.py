import frappe
from frappe import _
from frappe.utils import flt


def execute(filters=None):
	"""Submitted till cash in/out movements with filters for date range, outlet/POS profile, user, and reason."""
	filters = frappe._dict(filters or {})
	conditions = {"docstatus": 1}

	if filters.company:
		conditions["company"] = filters.company
	if filters.outlet:
		conditions["outlet"] = filters.outlet
	if filters.pos_profile:
		conditions["pos_profile"] = filters.pos_profile
	if filters.posted_by:
		conditions["posted_by"] = filters.posted_by
	if filters.reason:
		conditions["reason"] = filters.reason
	if filters.direction:
		conditions["direction"] = filters.direction

	if filters.from_date and filters.to_date:
		conditions["posting_date"] = ["between", [filters.from_date, filters.to_date]]
	elif filters.from_date:
		conditions["posting_date"] = [">=", filters.from_date]
	elif filters.to_date:
		conditions["posting_date"] = ["<=", filters.to_date]

	rows = frappe.get_all(
		"Till Cash Movement",
		filters=conditions,
		fields=[
			"name",
			"posting_date",
			"posting_time",
			"company",
			"outlet",
			"pos_profile",
			"pos_opening_entry",
			"direction",
			"reason",
			"amount",
			"note",
			"posted_by",
			"cash_account",
			"contra_account",
			"journal_entry",
		],
		order_by="posting_date desc, posting_time desc, creation desc",
	)

	currencies = {
		company: frappe.get_cached_value("Company", company, "default_currency")
		for company in {row.company for row in rows if row.company}
	}
	for row in rows:
		amt = flt(row.amount, 2)
		row.signed_amount = amt if row.direction == "In" else -amt
		row.currency = currencies.get(row.company)

	columns = [
		{"fieldname": "name", "label": _("Movement"), "fieldtype": "Link", "options": "Till Cash Movement", "width": 150},
		{"fieldname": "posting_date", "label": _("Date"), "fieldtype": "Date", "width": 100},
		{"fieldname": "posting_time", "label": _("Time"), "fieldtype": "Time", "width": 90},
		{"fieldname": "outlet", "label": _("Outlet"), "fieldtype": "Link", "options": "Store Outlets", "width": 140},
		{"fieldname": "pos_profile", "label": _("POS Profile"), "fieldtype": "Link", "options": "POS Profile", "width": 160},
		{"fieldname": "pos_opening_entry", "label": _("Opening Entry"), "fieldtype": "Link", "options": "POS Opening Entry", "width": 160},
		{"fieldname": "direction", "label": _("Direction"), "fieldtype": "Data", "width": 80},
		{"fieldname": "reason", "label": _("Reason"), "fieldtype": "Link", "options": "Till Cash Reason", "width": 190},
		{"fieldname": "signed_amount", "label": _("Net Cash"), "fieldtype": "Currency", "options": "currency", "width": 115},
		{"fieldname": "note", "label": _("Note"), "fieldtype": "Data", "width": 200},
		{"fieldname": "posted_by", "label": _("Posted By"), "fieldtype": "Link", "options": "User", "width": 160},
		{"fieldname": "cash_account", "label": _("Cash Account"), "fieldtype": "Link", "options": "Account", "width": 180},
		{"fieldname": "contra_account", "label": _("Contra Account"), "fieldtype": "Link", "options": "Account", "width": 180},
		{"fieldname": "journal_entry", "label": _("Journal Entry"), "fieldtype": "Link", "options": "Journal Entry", "width": 150},
	]
	return columns, rows
