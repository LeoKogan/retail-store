"""Give every store goals and opening hours to start with.

The opening hours table no longer has an amount per weekday. A store without any Keeps the
Lights On amount gets those older amounts, or the default. Stores with an amount keep theirs.
"""

import frappe
from frappe.utils import flt

from retail_store.goals import DAYS, DEFAULT_GOAL, MONTHS, add_default_hours

HOURS = "Store Outlet Hours"
GOALS = "Store Outlet Lights On Goal"


def execute():
	for name in frappe.get_all("Store Outlets", pluck="name"):
		outlet = frappe.get_doc("Store Outlets", name)
		set_goals(outlet)
		add_default_hours(outlet)
		for row in outlet.outlet_hours_and_target_sales:
			if row.is_new():
				row.db_insert()


def set_goals(outlet):
	days = [day.lower() for day in DAYS]
	if any(flt(row.get(day)) for row in outlet.lights_on_goals for day in days):
		return
	goals = get_old_amounts(outlet.name) or dict.fromkeys(days, DEFAULT_GOAL)
	rows = {row.month: row for row in outlet.lights_on_goals}
	for month in MONTHS:
		if month in rows:
			frappe.db.set_value(GOALS, rows[month].name, goals, update_modified=False)
		else:
			outlet.append("lights_on_goals", {"month": month, **goals}).db_insert()


def get_old_amounts(outlet):
	if not frappe.db.has_column(HOURS, "target_sales"):
		return None
	rows = frappe.db.sql(
		f"""select dayoftheweek, target_sales from `tab{HOURS}`
		where parent = %s and parenttype = 'Store Outlets' and open_or_close = 'Open' and target_sales > 0
		order by (parentfield = 'outlet_hours_and_target_sales'), idx""",
		outlet,
		as_dict=True,
	)
	found = {row.dayoftheweek.lower(): flt(row.target_sales) for row in rows if row.dayoftheweek}
	return {**{day.lower(): 0 for day in DAYS}, **found} if found else None
