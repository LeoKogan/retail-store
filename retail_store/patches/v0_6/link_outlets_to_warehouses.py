"""Link existing outlets to the ERPNext warehouse that has the same name."""

import frappe


def execute():
	taken = set(frappe.get_all("Store Outlets", filters={"warehouse": ["is", "set"]}, pluck="warehouse"))
	for outlet in frappe.get_all("Store Outlets", filters={"warehouse": ["is", "not set"]}, pluck="name"):
		matches = frappe.get_all(
			"Warehouse",
			filters={"warehouse_name": outlet, "is_group": 0, "disabled": 0},
			pluck="name",
		)
		# Several companies can use the same warehouse name. Leave those for a person to choose.
		if len(matches) != 1 or matches[0] in taken:
			continue
		frappe.db.set_value("Store Outlets", outlet, "warehouse", matches[0], update_modified=False)
		taken.add(matches[0])
