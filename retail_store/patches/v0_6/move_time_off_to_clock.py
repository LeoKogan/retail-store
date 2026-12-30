"""Point the existing portal menu entry at the Time Off section of /clock.

Runs before Frappe syncs portal menu items; otherwise the new route would be
added as a second menu item.
"""

import frappe


def execute():
	if not frappe.db.table_exists("Portal Menu Item"):
		return
	items = frappe.get_all(
		"Portal Menu Item",
		filters={
			"parent": "Portal Settings",
			"parentfield": "menu",
			"route": "/block-time-off",
			"reference_doctype": "Leave Application",
		},
		fields=["name", "title"],
	)
	changed = False
	for item in items:
		if (item.title or "").strip().lower() != "block time off":
			continue
		frappe.db.set_value(
			"Portal Menu Item",
			item.name,
			{"title": "My Time Off Requests", "route": "/clock#time-off"},
			update_modified=False,
		)
		changed = True
	if changed:
		frappe.clear_cache()
