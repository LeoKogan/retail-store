"""Write Retail Store Settings defaults that a Single never stored.

Frappe does not persist DocType defaults on a Single until someone saves the form.
Until then Int hours read as 0, hour lists are blank, and Check fields that default
to 1 read as off. This patch writes the DocType default only when the field is
missing from tabSingles, so a value someone already saved is left alone.

Send switches stay off: they are not written here, even when unset.
"""

import json
from pathlib import Path

import frappe

SETTINGS = "Retail Store Settings"
DOCTYPE_JSON = (
	Path(__file__).resolve().parents[2]
	/ "retail_store"
	/ "doctype"
	/ "retail_store_settings"
	/ "retail_store_settings.json"
)

# Global send / notification switches. Never write these, so they cannot turn on.
SEND_SWITCHES = {
	"hourly_report_enabled",
	"nightly_report_enabled",
	"product_health_email_enabled",
	"product_health_send_when_clean",
}

SKIP_FIELD_TYPES = {
	"Section Break",
	"Column Break",
	"Tab Break",
	"Table",
	"HTML",
	"Button",
}


def doctype_defaults():
	"""Field defaults from the Retail Store Settings DocType JSON."""
	data = json.loads(DOCTYPE_JSON.read_text(encoding="utf-8"))
	defaults = {}
	for field in data.get("fields") or []:
		name = field.get("fieldname")
		if not name or field.get("fieldtype") in SKIP_FIELD_TYPES:
			continue
		if name in SEND_SWITCHES:
			continue
		if "default" not in field:
			continue
		defaults[name] = field["default"]
	return defaults


def stored_fields():
	"""Fields that already have a row in tabSingles, including a deliberate 0 or blank."""
	rows = frappe.db.sql(
		"select field from `tabSingles` where doctype=%s",
		SETTINGS,
		as_dict=True,
	)
	return {row.field if hasattr(row, "field") else row.get("field") for row in rows or []}


def execute():
	stored = stored_fields()
	written = False
	for field, default in doctype_defaults().items():
		if field in stored:
			continue
		frappe.db.set_single_value(SETTINGS, field, default, update_modified=False)
		written = True
	if written and hasattr(frappe, "clear_document_cache"):
		frappe.clear_document_cache(SETTINGS, SETTINGS)
