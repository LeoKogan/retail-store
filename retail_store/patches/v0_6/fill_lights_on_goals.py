"""Start the Keeps the Lights On table from the amounts per weekday that outlets already have."""

import frappe

from retail_store.goals import prepare_lights_on_goals


def execute():
	for name in frappe.get_all("Store Outlets", pluck="name"):
		outlet = frappe.get_doc("Store Outlets", name)
		prepare_lights_on_goals(outlet)
		for row in outlet.lights_on_goals:
			if row.is_new():
				row.db_insert()
