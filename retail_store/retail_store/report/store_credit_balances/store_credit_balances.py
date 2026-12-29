import frappe
from frappe import _
from frappe.query_builder.functions import Max, Sum


def execute(filters=None):
	"""Every customer who has store credit to spend, so the total can be checked against the account."""
	filters = frappe._dict(filters or {})
	entry = frappe.qb.DocType("Store Credit Entry")
	balance = Sum(entry.amount)
	query = (
		frappe.qb.from_(entry)
		.select(
			entry.customer,
			Max(entry.customer_name).as_("customer_name"),
			entry.company,
			balance.as_("balance"),
			Max(entry.posting_date).as_("last_change"),
		)
		.where(entry.docstatus == 1)
		.groupby(entry.customer, entry.company)
		.having(balance != 0)
		.orderby(balance, order=frappe.qb.desc)
	)
	if filters.company:
		query = query.where(entry.company == filters.company)
	rows = query.run(as_dict=True)
	currencies = {
		company: frappe.get_cached_value("Company", company, "default_currency")
		for company in {row.company for row in rows}
	}
	for row in rows:
		row.currency = currencies[row.company]

	columns = [
		{"fieldname": "customer", "label": _("Customer"), "fieldtype": "Link", "options": "Customer", "width": 200},
		{"fieldname": "customer_name", "label": _("Customer Name"), "fieldtype": "Data", "width": 220},
		{"fieldname": "company", "label": _("Company"), "fieldtype": "Link", "options": "Company", "width": 180},
		{"fieldname": "balance", "label": _("Balance"), "fieldtype": "Currency", "options": "currency", "width": 130},
		{"fieldname": "last_change", "label": _("Last Change"), "fieldtype": "Date", "width": 120},
	]
	return columns, rows
