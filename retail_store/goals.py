"""Daily sales goals: "Keeps the Lights On" amounts and today's target for each store.

Each outlet has a table with the least it must sell on each day of the week, month by
month. The goal of a day (Store Sales Targets.sales_target) is that amount or the
target for the day, whichever is higher. The target for the day is last year's sales
plus the outlet's Sales Target Increase; people can type another one over it.

The company's goal is all the store goals together, plus last year's online and other sales with the
increase from Retail Store Settings. It doesn't change anyone's commission.
"""

import frappe
from frappe import _
from frappe.utils import add_days, flt, getdate, today

from retail_store.backfill import MARKER

MONTHS = (
	"January", "February", "March", "April", "May", "June",
	"July", "August", "September", "October", "November", "December",
)  # fmt: skip
DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


DEFAULT_GOAL = 100
DEFAULT_HOURS = ("09:00:00", "17:00:00")


def get_lights_on_goal(outlet, date):
	date = getdate(date)
	if is_closed(outlet, date):
		return 0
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
	from retail_store.pos.gift_card_sales import without_gift_cards

	recorded = frappe.db.get_value(
		"Store Sales Targets", {"outlet_name": outlet.name, "sales_target_date": date}, "actual_sales"
	)
	if flt(recorded) or not outlet.warehouse:
		return flt(recorded)

	# By warehouse, because sales from before the till was used have no register.
	invoice = frappe.qb.DocType("Sales Invoice")
	item = frappe.qb.DocType("Sales Invoice Item")
	query = (
		frappe.qb.from_(item)
		.join(invoice)
		.on(invoice.name == item.parent)
		.select(item.base_net_amount)
		.where(invoice.docstatus == 1)
		.where(invoice.is_opening != "Yes")
		.where(invoice.posting_date == date)
		.where(item.warehouse == outlet.warehouse)
	)
	amounts = without_gift_cards(query, item).run(pluck=True)
	return flt(sum(flt(amount) for amount in amounts), 2)


def get_hours(outlet):
	"""{weekday: opening hours row}. The first table is a leftover from older versions."""
	rows = outlet.get("outlet_hours_and_target_sales") or outlet.get("outlet_hours") or []
	return {row.dayoftheweek: row for row in rows}


def is_closed(outlet, date):
	hours = get_hours(outlet).get(DAYS[date.weekday()])
	return bool(hours and hours.open_or_close == "Closed")


def add_default_hours(outlet):
	"""A new store starts open every day. People change it on the outlet."""
	if get_hours(outlet):
		return
	for day in DAYS:
		outlet.append(
			"outlet_hours_and_target_sales",
			{
				"dayoftheweek": day,
				"open_or_close": "Open",
				"open_time": DEFAULT_HOURS[0],
				"close_time": DEFAULT_HOURS[1],
			},
		)


def prepare_lights_on_goals(outlet):
	"""Keep one row for each month. New rows start with the default amount."""
	months = [row.month for row in outlet.lights_on_goals]
	for month in months:
		if months.count(month) > 1:
			frappe.throw(_("Keeps the Lights On has {0} more than once.").format(_(month)))

	for month in MONTHS:
		if month not in months:
			outlet.append("lights_on_goals", {"month": month, **{day.lower(): DEFAULT_GOAL for day in DAYS}})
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
	if is_closed(outlet, date) or not (lights_on or base):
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


def get_company_goal(date=None):
	"""The whole company on a day, for the Sales Goals page (hooks.py, jinja)."""
	date = getdate(date or today())
	stores = frappe.get_all(
		"Store Sales Targets", filters={"sales_target_date": date}, fields=["sales_target", "actual_sales"]
	)
	# The field kept its first name. People see "Online and Other Sales Target Increase".
	increase = flt(frappe.db.get_single_value("Retail Store Settings", "wholesale_target_increase"))
	last_year = get_other_sales_last_year(add_days(date, -364))
	other_sales = frappe._dict(
		target=max(flt(last_year * (1 + increase / 100), 2), 0), actual=get_other_sales(date)
	)
	return frappe._dict(
		other_sales=other_sales,
		company=frappe._dict(
			target=flt(sum(flt(row.sales_target) for row in stores) + other_sales.target, 2),
			actual=flt(sum(flt(row.actual_sales) for row in stores) + other_sales.actual, 2),
		),
	)


def _row_field(row, name):
	"""Read a field from a dict, frappe._dict, or any row that supports attributes."""
	if row is None:
		return None
	if isinstance(row, dict):
		return row.get(name)
	getter = getattr(row, "get", None)
	if callable(getter):
		try:
			return getter(name)
		except TypeError:
			return getter(name, None)
	return getattr(row, name, None)


def find_store_warehouse(row, store_warehouses):
	"""The store of a till sale: its register's, or else the one on the invoice.

	A backfilled sale can carry the register of whoever ran the import, so for those the
	item rows count first. Rows may be dicts or frappe._dict objects.
	"""
	places = [_row_field(row, "warehouse"), _row_field(row, "set_warehouse"), _row_field(row, "item_warehouse")]
	if _row_field(row, "backfilled"):
		places.reverse()
	return next((place for place in places if place in store_warehouses), None)


def get_store_companies():
	"""The stores' own company, so that another company on the site doesn't count."""
	return frappe.get_all(
		"Warehouse", filters={"name": ["in", get_store_warehouses() or [""]]}, pluck="company", distinct=True, order_by=None
	) or [frappe.db.get_single_value("Global Defaults", "default_company") or ""]


def get_store_warehouses():
	return frappe.get_all("Store Outlets", filters={"warehouse": ["is", "set"]}, pluck="warehouse")


def get_other_sales_last_year(date):
	"""Everything invoiced that get_store_sales doesn't count for a store."""
	from retail_store.pos.gift_card_sales import without_gift_cards

	invoice = frappe.qb.DocType("Sales Invoice")
	item = frappe.qb.DocType("Sales Invoice Item")
	query = (
		frappe.qb.from_(item)
		.join(invoice)
		.on(invoice.name == item.parent)
		.select(item.warehouse, item.base_net_amount)
		.where(invoice.docstatus == 1)
		.where(invoice.is_opening != "Yes")
		.where(invoice.company.isin(get_store_companies()))
		.where(invoice.posting_date == date)
	)
	rows = without_gift_cards(query, item).run(as_dict=True)
	stores = set(get_store_warehouses())
	return flt(sum(flt(row.base_net_amount) for row in rows if row.warehouse not in stores), 2)


def get_other_sales(date):
	"""Everything invoiced that sales.py doesn't count for a store."""
	from retail_store.pos.gift_card_sales import without_gift_cards

	invoice = frappe.qb.DocType("Sales Invoice")
	item = frappe.qb.DocType("Sales Invoice Item")
	profile = frappe.qb.DocType("POS Profile")
	query = (
		frappe.qb.from_(item)
		.join(invoice)
		.on(invoice.name == item.parent)
		.left_join(profile)
		.on(profile.name == invoice.pos_profile)
		.select(
			invoice.is_pos,
			invoice.is_consolidated,
			invoice.set_warehouse,
			invoice[MARKER].as_("backfilled"),
			item.warehouse.as_("item_warehouse"),
			item.base_net_amount,
			profile.warehouse,
		)
		.where(invoice.docstatus == 1)
		.where(invoice.is_opening != "Yes")
		.where(invoice.company.isin(get_store_companies()))
		.where(invoice.posting_date == date)
	)
	rows = without_gift_cards(query, item).run(as_dict=True)
	return add_up_other_sales(rows, set(get_store_warehouses()))


def add_up_other_sales(rows, store_warehouses):
	"""A till sale belongs to its register's store. Without a till, the warehouse on the row decides."""

	def in_store(row):
		if row.is_pos or row.is_consolidated:
			return bool(find_store_warehouse(row, store_warehouses))
		return row.item_warehouse in store_warehouses

	return flt(sum(flt(row.base_net_amount) for row in rows if not in_store(row)), 2)
