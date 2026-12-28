"""Rename automation records from earlier Retail releases before fixtures sync.

Previous identifiers are stored as SHA-256 digests. Renaming keeps existing
records and their scheduled jobs instead of creating duplicates.
"""

import hashlib

import frappe

LEGACY_RECORDS = {
	("Client Script", "ab9b17821c8de3b9368f3afa9478ed7eec486d98c414727aeaea815853ee6686"): "Retail Store Schedule-Form",
	("Server Script", "91321d7efeadf2f88eb498672c3c99a06fb3e24b9c48f2f5f3ea2feb73f28315"): "Retail Sales Commissions Hourly Calculation",
	("Server Script", "6c5860abb8957b586054d72016c536410ae03c3efd49ea35dfdddce65969faea"): "Update Retail Sales Commissions on Timesheet Submit",
	("Server Script", "7ad2b37b5af08120e202ef0c4a47408802fc1b8498c0e86329b488a50a8085d8"): "Retail Alert on Missed Clock-In",
}


def execute():
	for doctype in ("Client Script", "Server Script"):
		if not frappe.db.table_exists(doctype):
			continue
		for old in frappe.get_all(doctype, filters={"module": "Retail"}, pluck="name"):
			digest = hashlib.sha256(old.encode("utf-8")).hexdigest()
			new = LEGACY_RECORDS.get((doctype, digest))
			if not new:
				continue
			if frappe.db.exists(doctype, new):
				# Keep the current record and stop the previous one from running.
				if doctype == "Server Script":
					doc = frappe.get_doc(doctype, old)
					doc.disabled = 1
					doc.save(ignore_permissions=True)
					for job in frappe.get_all("Scheduled Job Type", filters={"server_script": old}, pluck="name"):
						frappe.db.set_value("Scheduled Job Type", job, "stopped", 1)
				else:
					frappe.db.set_value(doctype, old, "enabled", 0)
			else:
				frappe.rename_doc(doctype, old, new, force=True, ignore_permissions=True, show_alert=False)

	if frappe.db.table_exists("Portal Menu Item"):
		legacy_routes = {
			"8b26c52d36df0af5e9ac157961dbb80ce2d10283042791c6c939a6eafc5564bd",
			"a193a17ff39d4d5399c2b98166bfd3c5e395e59e1d952ef662e83d0faae576ef",
		}
		for item in frappe.get_all("Portal Menu Item", filters={"parent": "Portal Settings"}, fields=["name", "route"]):
			if item.route and hashlib.sha256(item.route.encode("utf-8")).hexdigest() in legacy_routes:
				frappe.db.delete("Portal Menu Item", {"name": item.name})
	frappe.clear_cache()
