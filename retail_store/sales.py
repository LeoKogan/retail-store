"""Fill store and employee sales from the till, every hour.

* Store Sales Targets.actual_sales: a store's sales on a day: its till, and invoices
  made without a till from its warehouse.
* Store Sales By Employee.sales: an employee's till sales on a day.

Sales are before tax, after discounts, without sold gift cards (what they buy counts), and returns are taken off on the day of the
return. The store is the outlet linked to the register's warehouse (POS Profile), or
to the warehouse on the invoice; for past sales the item rows decide. The employee is the one whose user made the sale; a
return counts against whoever made the original sale. Past sales copied from another system
count for the store only: their user is whoever ran the import.

Days on which a store or employee has no invoice at all are left alone, so sales
that are entered or imported for stores without a till stay as they are. A day without
a Store Sales Targets record is skipped.
"""

from collections import defaultdict

import frappe
from frappe.utils import add_days, flt, getdate, today

from retail_store.backfill import MARKER
from retail_store.goals import add_todays_targets, find_store_warehouse


def fill_sales_from_till():
	"""Scheduled job. Adds today's targets, then covers the current payroll period, and always yesterday."""
	add_todays_targets()

	period_starts = frappe.get_all(
		"Payroll Period",
		filters={"start_date": ["<=", today()], "end_date": [">=", today()]},
		pluck="start_date",
	)
	from_date = min(getdate(d) for d in [add_days(today(), -1), *period_starts])

	warehouses = {
		o.warehouse: o.name
		for o in frappe.get_all(
			"Store Outlets", filters={"warehouse": ["is", "set"]}, fields=["name", "warehouse"]
		)
	}
	outlets, employees = add_up_sales(
		get_till_invoices(from_date),
		warehouses,
		{e.user_id: e.name for e in frappe.get_all(
			"Employee", filters={"user_id": ["is", "set"]}, fields=["name", "user_id"]
		)},
	)
	for (date, outlet), sales in add_invoiced_sales(outlets, get_invoiced_rows(from_date), warehouses).items():
		set_store_sales(date, outlet, sales)
	for (date, employee), sales in employees.items():
		set_employee_sales(date, employee, sales)


def get_till_invoices(from_date):
	"""Till invoices, cancelled ones too, so that a cancelled sale brings its day back down."""
	from retail_store.pos.gift_card_sales import take_gift_cards_off

	rows = []
	for doctype in ("Sales Invoice", "POS Invoice"):
		invoice = frappe.qb.DocType(doctype)
		original = frappe.qb.DocType(doctype).as_("original")
		item = frappe.qb.DocType(f"{doctype} Item")
		profile = frappe.qb.DocType("POS Profile")
		query = (
			frappe.qb.from_(invoice)
			.left_join(original)
			.on(original.name == invoice.return_against)
			.left_join(item)
			.on((item.parent == invoice.name) & (item.idx == 1))
			.left_join(profile)
			.on(profile.name == invoice.pos_profile)
			.select(
				invoice.name,
				invoice.docstatus,
				invoice.posting_date,
				invoice.base_net_total,
				invoice.set_warehouse,
				invoice.owner,
				original.owner.as_("sold_by"),
				item.warehouse.as_("item_warehouse"),
				profile.warehouse,
			)
			.where(invoice.is_pos == 1)
			.where(invoice.docstatus > 0)
			.where(invoice.posting_date >= from_date)
			.where(invoice.posting_date <= today())
		)
		if doctype == "Sales Invoice":
			# These repeat POS Invoices that are already counted.
			query = query.where(invoice.is_consolidated == 0)
			query = query.select(invoice[MARKER].as_("backfilled"), original[MARKER].as_("original_backfilled"))
		rows += take_gift_cards_off(query.run(as_dict=True), doctype)
	return rows


def add_up_sales(invoices, outlet_by_warehouse, employee_by_user):
	"""Return ({(date, outlet): sales}, {(date, employee): sales})."""
	outlets, employees = defaultdict(float), defaultdict(float)
	for row in invoices:
		amount = flt(row.base_net_total) if row.docstatus == 1 else 0
		outlet = outlet_by_warehouse.get(find_store_warehouse(row, outlet_by_warehouse))
		imported = row.get("backfilled") or row.get("original_backfilled")
		employee = None if imported else employee_by_user.get(row.sold_by or row.owner)
		if outlet:
			outlets[(row.posting_date, outlet)] += amount
		if employee:
			employees[(row.posting_date, employee)] += amount
	return (
		{key: flt(sales, 2) for key, sales in outlets.items()},
		{key: flt(sales, 2) for key, sales in employees.items()},
	)


def get_invoiced_rows(from_date):
	"""Rows of invoices made without a till, such as online orders. Cancelled ones too, as above."""
	from retail_store.pos.gift_card_sales import without_gift_cards

	invoice = frappe.qb.DocType("Sales Invoice")
	item = frappe.qb.DocType("Sales Invoice Item")
	query = (
		frappe.qb.from_(item)
		.join(invoice)
		.on(invoice.name == item.parent)
		.select(invoice.docstatus, invoice.posting_date, item.warehouse, item.base_net_amount)
		.where(invoice.is_pos == 0)
		.where(invoice.is_consolidated == 0)
		.where(invoice.is_opening != "Yes")
		.where(invoice.docstatus > 0)
		.where(invoice.posting_date >= from_date)
		.where(invoice.posting_date <= today())
	)
	return without_gift_cards(query, item).run(as_dict=True)


def add_invoiced_sales(outlets, rows, outlet_by_warehouse):
	"""What is invoiced from a store's warehouse counts for that store, as it does in last year's sales."""
	totals = defaultdict(float, outlets)
	for row in rows:
		outlet = outlet_by_warehouse.get(row.warehouse)
		if outlet:
			totals[(row.posting_date, outlet)] += flt(row.base_net_amount) if row.docstatus == 1 else 0
	return {key: flt(sales, 2) for key, sales in totals.items()}


def set_store_sales(date, outlet, sales):
	names = frappe.get_all(
		"Store Sales Targets",
		filters={"sales_target_date": date, "outlet_name": outlet},
		order_by="creation",
		pluck="name",
		limit=1,
	)
	if names:
		save_if_changed(frappe.get_doc("Store Sales Targets", names[0]), "actual_sales", sales)


def set_employee_sales(date, employee, sales):
	name = frappe.db.get_value("Store Sales By Employee", {"date": date, "employee": employee})
	if name:
		save_if_changed(frappe.get_doc("Store Sales By Employee", name), "sales", sales)
		return
	period = frappe.db.get_value(
		"Payroll Period", {"start_date": ["<=", date], "end_date": [">=", date]}
	)
	doc = frappe.new_doc("Store Sales By Employee")
	doc.update({"date": date, "employee": employee, "sales": sales, "payroll_period": period})
	doc.insert(ignore_permissions=True)


def save_if_changed(doc, field, value):
	if flt(doc.get(field), 2) == value:
		return
	doc.set(field, value)
	doc.save(ignore_permissions=True)
