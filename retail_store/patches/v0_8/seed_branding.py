"""Preserve the previous branding on existing sites.

Reads migration seed data. Frappe does not run patches on fresh installs, so new
sites start with blank branding. Values already saved by staff are never replaced.
"""

import json
from pathlib import Path

import frappe

SEED = Path(__file__).resolve().parents[2] / "migration_data" / "branding.json"
SETTINGS = "Retail Store Settings"


def empty(value):
	return value is None or not str(value).strip()


def execute():
	from retail_store.site_branding import ADDRESS_FIELDS
	from retail_store.site_branding import address_lines as format_address

	company_name = lambda: frappe.db.get_single_value("Global Defaults", "default_company")

	seed = json.loads(SEED.read_text(encoding="utf-8"))
	for field, value in seed["settings"].items():
		if empty(frappe.db.get_single_value(SETTINGS, field)):
			frappe.db.set_single_value(SETTINGS, field, value, update_modified=False)

	# Each existing site keeps the public address it already used.
	if empty(frappe.db.get_single_value(SETTINGS, "public_portal_url")):
		conf = frappe.conf or {}
		host = conf.get("host_name") or conf.get("hostname")
		if host and str(host).strip():
			host = str(host).strip().rstrip("/")
			if not host.startswith(("http://", "https://")):
				host = "https://" + host
			frappe.db.set_single_value(SETTINGS, "public_portal_url", host, update_modified=False)

	existing = frappe.get_all(
		"Retail Store Location",
		filters={"parent": SETTINGS, "parenttype": SETTINGS, "parentfield": "store_locations"},
		pluck="name",
	)
	if not existing:
		company = company_name()
		linked = set()
		if company:
			linked = set(
				frappe.get_all(
					"Dynamic Link",
					filters={"parenttype": "Address", "link_doctype": "Company", "link_name": company},
					pluck="parent",
				)
			)
		for index, location in enumerate(seed["store_locations"], 1):
			address_name = ""
			for row in frappe.get_all(
				"Address",
				filters={"address_line1": location["street"]},
				fields=ADDRESS_FIELDS,
				order_by="creation asc",
			):
				# Customer addresses can be the same street; only reuse company addresses.
				if row.name in linked and not row.get("disabled") and format_address(row) == location["location_address"]:
					address_name = row.name
					break
			frappe.get_doc(
				{
					"doctype": "Retail Store Location",
					"name": frappe.generate_hash(length=10),
					"parent": SETTINGS,
					"parenttype": SETTINGS,
					"parentfield": "store_locations",
					"idx": index,
					"location_name": location["location_name"],
					"location_code": location["location_code"],
					"address": address_name or None,
					"location_address": "" if address_name else location["location_address"],
					"footer_order": location["footer_order"],
				}
			).db_insert()

	# Replace the previous job-application link in this site's navigation.
	legacy = seed.get("legacy_work_with_us_url")
	if legacy:
		for row in frappe.get_all(
			"Top Bar Item", filters={"parent": "Website Settings", "parentfield": "top_bar_items"},
			fields=["name", "label", "url"],
		):
			if (row.label or "").strip().lower() == "work with us" and legacy in (row.url or ""):
				frappe.db.set_value("Top Bar Item", row.name, "url", "/job_application/new")

	if hasattr(frappe, "clear_document_cache"):
		frappe.clear_document_cache(SETTINGS, SETTINGS)
