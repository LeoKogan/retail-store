"""Daily sales goals: "Keeps the Lights On" amounts and today's target for each store.

Each outlet has a table with the least it must sell on each day of the week, month by
month. The goal of a day (Store Sales Targets.sales_target) is that amount or the
target for the day, whichever is higher. The target for the day is last year's sales
plus the outlet's Sales Target Increase; people can type another one over it.
"""

import frappe
from frappe import _
from frappe.utils import add_days, flt, getdate, today

MONTHS = (
	"January", "February", "March", "April", "May", "June",
	"July", "August", "September", "October", "November", "December",
)  # fmt: skip
DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


def get_lights_on_goal(outlet, date):
	date = getdate(date)
	for row in outlet.get("lights_on_goals") or []:
		if row.month == MONTHS[date.month - 1]:
			return flt(row.get(DAYS[date.weekday()].lower()))
	return 0


def get_last_years_target(outlet, date):
	"""Sales on the same weekday last year (52 weeks ago), plus the outlet's increase."""
	sales = get_store_sales(outlet, add_days(getdate(date), -364))
	return max(flt(sales * (1 + flt(outlet.sales_target_increase) / 100), 2), 0)


def get_store_sales(outlet, date):
	"""Sales before tax, less returns: as recorded for the day, or else from the invoices."""
	recorded = frappe.db.get_value(
		"Store Sales Targets", {"outlet_name": outlet.name, "sales_target_date": date}, "actual_sales"
	)
	if flt(recorded) or not outlet.warehouse:
		return flt(recorded)

	# By warehouse, because sales from before the till was used have no register.
	invoice = frappe.qb.DocType("Sales Invoice")
	item = frappe.qb.DocType("Sales Invoice Item")
	amounts = (
		frappe.qb.from_(item)
		.join(invoice)
		.on(invoice.name == item.parent)
		.select(item.base_net_amount)
		.where(invoice.docstatus == 1)
		.where(invoice.posting_date == date)
		.where(item.warehouse == outlet.warehouse)
	).run(pluck=True)
	return flt(sum(flt(amount) for amount in amounts), 2)


def get_hours(outlet):
	"""{weekday: opening hours row}. The first table is a leftover from older versions."""
	rows = outlet.get("outlet_hours_and_target_sales") or outlet.get("outlet_hours") or []
	return {row.dayoftheweek: row for row in rows}


def prepare_lights_on_goals(outlet):
	"""Keep one row for each month. New rows start with the older amounts per weekday."""
	months = [row.month for row in outlet.lights_on_goals]
	for month in months:
		if months.count(month) > 1:
			frappe.throw(_("Keeps the Lights On has {0} more than once.").format(_(month)))

	hours = get_hours(outlet)
	start = {
		day.lower(): flt(hours[day].target_sales) if day in hours and hours[day].open_or_close == "Open" else 0
		for day in DAYS
	}
	for month in MONTHS:
		if month not in months:
			outlet.append("lights_on_goals", {"month": month, **start})
	outlet.lights_on_goals.sort(key=lambda row: MONTHS.index(row.month))
	for idx, row in enumerate(outlet.lights_on_goals, 1):
		row.idx = idx


def add_todays_targets():
	"""Part of the hourly job: every open store gets a target record for today."""
	for name in frappe.get_all("Store Outlets", filters={"status": ["!=", "Closed"]}, pluck="name"):
		add_todays_target(frappe.get_doc("Store Outlets", name))


def add_todays_target(outlet):
	date = getdate(today())
	if frappe.db.exists("Store Sales Targets", {"outlet_name": outlet.name, "sales_target_date": date}):
		return
	lights_on = get_lights_on_goal(outlet, date)
	base = get_last_years_target(outlet, date)
	hours = get_hours(outlet).get(DAYS[date.weekday()])
	closed = hours and hours.open_or_close == "Closed"
	if closed or not (lights_on or base):
		return
	doc = frappe.new_doc("Store Sales Targets")
	doc.update(
		{
			"outlet_name": outlet.name,
			"sales_target_date": date,
			"base_target": base,
			"lights_on_target": lights_on,
			"actual_sales": 0,
		}
	)
	doc.insert(ignore_permissions=True, set_name=f"{outlet.name}-{date}")


def update_goals(outlet):
	"""The outlet changed: bring today's and later goals in line."""
	if outlet.status != "Closed":
		add_todays_target(outlet)
	before = outlet.get_doc_before_save()
	for name in frappe.get_all(
		"Store Sales Targets",
		filters={"outlet_name": outlet.name, "sales_target_date": [">=", today()]},
		pluck="name",
	):
		doc = frappe.get_doc("Store Sales Targets", name)
		old_base, old_lights_on = flt(doc.base_target), flt(doc.lights_on_target)
		lights_on = get_lights_on_goal(outlet, doc.sales_target_date)
		# A target that someone typed in stays.
		if before and old_base == get_last_years_target(before, doc.sales_target_date):
			doc.base_target = get_last_years_target(outlet, doc.sales_target_date)
		if flt(doc.base_target) == old_base and lights_on == old_lights_on:
			continue
		if not lights_on and not flt(doc.base_target) and old_lights_on:
			# The only amount was taken away, so there is no goal for this day any more.
			if not flt(doc.actual_sales):
				doc.delete(ignore_permissions=True)
			continue
		doc.save(ignore_permissions=True)
