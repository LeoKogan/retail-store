"""External POS ID link: the fields that tie ERPNext records to their External POS records.

Crafted Goods runs the External POS and ERPNext side by side until the External POS is
retired. Every synced record keeps the ID it has in the External POS, so later syncs and
checks can find the same record again:

* Item.product_id                              External POS product ID
* Consignor Product.item / .product_id         consignor product -> Item, and its product ID
* Customer.custom_external_id                  External POS customer ID (customer sync)
* Customer.custom_external_customer_code       External POS customer code
* Customer.custom_external_customer_id         External POS customer ID (sales, loyalty, store credit)
* Supplier.supplier_id                         External POS supplier ID
* Sales Invoice.custom_external_sale_id        External POS sale ID (daily sales pull)
* Sales Invoice.custom_external_receipt        External POS receipt number
* Sales Invoice Item.custom_external_line_id   External POS sale line ID
* Sales Invoice.external_id                    sale ID of the system a past sale came from
                                               (already a retail_store fixture)

These fields used to be created by the temporary migration app temp_mig. temp_mig is
uninstalled after the cutover, so retail_store now owns them: same fieldnames, so the
stored IDs are adopted, never duplicated. Frappe deletes every Custom Field and Property
Setter whose ``module`` belongs to an app when that app is uninstalled, so ownership here
means ``module = "Retail Store"``.

No imports from temp_mig or any other custom app.
"""

from __future__ import annotations

import json
from pathlib import Path

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_field

OWNER_MODULE = "Retail Store"

# Same fieldnames and definitions as the records already on the sites.
ID_LINK_FIELDS = {
	"Item": [
		{
			"fieldname": "product_id",
			"label": "Product ID",
			"fieldtype": "Data",
			"insert_after": "item_code",
			"unique": 1,
			"in_standard_filter": 1,
			"in_global_search": 1,
			"search_index": 1,
			"translatable": 0,
			"read_only": 1,
			"set_only_once": 0,
			"hidden": 0,
			"reqd": 0,
			"no_copy": 1,
			"description": (
				"Stable external product ID (External POS today; Shopify later). "
				"Unique. Filled by sync, not edited by hand. Once set, it cannot be changed."
			),
		},
	],
	"Consignor Product": [
		{
			"fieldname": "item",
			"label": "Item",
			"fieldtype": "Link",
			"options": "Item",
			"insert_after": "product_sku",
			"in_standard_filter": 1,
			"reqd": 0,
			"read_only": 0,
			"hidden": 0,
			"translatable": 0,
			"description": "ERPNext Item for this consignor SKU. product_id is fetched from this Item.",
		},
		{
			"fieldname": "product_id",
			"label": "Product ID",
			"fieldtype": "Data",
			"insert_after": "item",
			"fetch_from": "item.product_id",
			"fetch_if_empty": 0,
			"read_only": 1,
			"in_standard_filter": 1,
			"search_index": 1,
			"translatable": 0,
			"reqd": 0,
			"hidden": 0,
			"no_copy": 1,
			"description": "Fetched from Item.product_id. Same External POS (later Shopify) ID as the Item. Not edited by hand.",
		},
	],
	"Customer": [
		{
			"fieldname": "custom_external_id",
			"label": "External POS Customer ID",
			"fieldtype": "Data",
			"insert_after": "customer_group",
			"read_only": 1,
			"no_copy": 1,
			"search_index": 1,
			"description": "Customer ID in the External POS. Used to match customers on every sync.",
		},
		{
			"fieldname": "custom_external_customer_code",
			"label": "External POS Customer Code",
			"fieldtype": "Data",
			"insert_after": "custom_external_id",
			"read_only": 1,
			"no_copy": 1,
			"description": "Customer code in the External POS.",
		},
		{
			"fieldname": "custom_external_customer_id",
			"label": "External POS Customer ID",
			"fieldtype": "Data",
			"insert_after": "customer_group",
			"search_index": 1,
			"read_only": 1,
			"description": "Customer ID in the External POS, used by the sales, loyalty and store credit imports.",
		},
	],
	"Supplier": [
		{
			"fieldname": "supplier_id",
			"label": "Supplier ID (External POS)",
			"fieldtype": "Data",
			"insert_after": "supplier_name",
			"unique": 1,
			"read_only": 1,
			"no_copy": 1,
			"description": "External POS supplier ID.",
		},
	],
	"Sales Invoice": [
		{
			"fieldname": "custom_external_sale_id",
			"label": "External POS Sale ID",
			"fieldtype": "Data",
			"insert_after": "po_no",
			"read_only": 1,
			"no_copy": 1,
			"search_index": 1,
			"description": "Sale ID in the External POS. Stops the same sale being imported twice.",
		},
		{
			"fieldname": "custom_external_receipt",
			"label": "External POS Receipt #",
			"fieldtype": "Data",
			"insert_after": "custom_external_sale_id",
			"search_index": 1,
			"read_only": 1,
		},
	],
	"Sales Invoice Item": [
		{
			"fieldname": "custom_external_line_id",
			"label": "External POS Line ID",
			"fieldtype": "Data",
			"insert_after": "item_code",
			"search_index": 1,
			"read_only": 1,
			"no_copy": 1,
		},
	],
}

# Older ID columns kept (hidden) on Item for history. Not created here; only taken over
# when they exist, so uninstalling temp_mig cannot remove them.
LEGACY_ID_FIELDS = (
	("Item", "custom_external_product_id"),
	("Item", "custom_external_legacy_sku"),
	("Item", "custom_external_tab"),
)

# Property Setters that keep Items named by SKU and searchable by product_id.
ID_LINK_PROPERTY_SETTERS = (
	"Item-main-autoname",
	"Item-main-search_fields",
	"Consignor Product-external_product_id-hidden",
	"Consignor Product-main-search_fields",
)


def _doctype_exists(doctype: str) -> bool:
	return bool(frappe.db.exists("DocType", doctype))


def ensure_id_link_fields() -> list[str]:
	"""Create any missing ID-link Custom Field with its existing fieldname. Idempotent.

	An existing field is adopted as it is: its definition and data are not changed here,
	only its module (see take_over_id_link_fields). Fields on a DocType that is not
	installed (for example Consignor Product without the consignor app) are skipped.
	"""
	created = []
	for doctype, fields in ID_LINK_FIELDS.items():
		if not _doctype_exists(doctype):
			continue
		for df in fields:
			if frappe.db.exists("Custom Field", {"dt": doctype, "fieldname": df["fieldname"]}):
				continue
			create_custom_field(
				doctype,
				frappe._dict({**df, "module": OWNER_MODULE, "is_system_generated": 0}),
				ignore_validate=False,
			)
			created.append(f"{doctype}-{df['fieldname']}")
		frappe.clear_cache(doctype=doctype)
	return created


def _id_link_custom_field_names() -> list[tuple[str, str, str]]:
	"""(Custom Field name, doctype, fieldname) for every ID-link field that exists."""
	out = []
	wanted = [(dt, df["fieldname"]) for dt, fields in ID_LINK_FIELDS.items() for df in fields]
	wanted += list(LEGACY_ID_FIELDS)
	wanted.append(("Sales Invoice", "external_id"))
	for doctype, fieldname in wanted:
		name = frappe.db.get_value("Custom Field", {"dt": doctype, "fieldname": fieldname}, "name")
		if name:
			out.append((name, doctype, fieldname))
	return out


def take_over_id_link_fields() -> dict:
	"""Make retail_store the owner (module) of the ID-link Custom Fields and Property Setters.

	Only the module is changed, with a direct database update, so no column or value is
	touched. Safe to run again: records already owned by Retail Store are left alone.
	"""
	changed = {"custom_fields": [], "property_setters": []}
	if not frappe.db.exists("Module Def", OWNER_MODULE):
		return changed
	for name, doctype, fieldname in _id_link_custom_field_names():
		module = frappe.db.get_value("Custom Field", name, "module")
		if module != OWNER_MODULE:
			frappe.db.set_value("Custom Field", name, "module", OWNER_MODULE, update_modified=False)
			changed["custom_fields"].append({"name": name, "old_module": module})
			frappe.clear_cache(doctype=doctype)
	for name in ID_LINK_PROPERTY_SETTERS:
		if not frappe.db.exists("Property Setter", name):
			continue
		module = frappe.db.get_value("Property Setter", name, "module")
		if module != OWNER_MODULE:
			frappe.db.set_value("Property Setter", name, "module", OWNER_MODULE, update_modified=False)
			changed["property_setters"].append({"name": name, "old_module": module})
	return changed


def setup_id_link_fields() -> dict:
	"""Create missing ID-link fields, then take ownership of all of them. Idempotent."""
	created = ensure_id_link_fields()
	taken = take_over_id_link_fields()
	return {"created": created, **taken}


# Mapping exported as a backup before temp_mig is uninstalled.
MAPPING = (
	("Item", "product_id"),
	("Consignor Product", "product_id"),
	("Customer", "custom_external_id"),
	("Customer", "custom_external_customer_id"),
	("Customer", "custom_external_customer_code"),
	("Supplier", "supplier_id"),
	("Sales Invoice", "custom_external_sale_id"),
	("Sales Invoice", "external_id"),
)


def export_id_link_mapping(path: str | None = None) -> dict:
	"""Write every stored External POS ID to a JSON file in the site's private files.

	Read-only on the database. Run before uninstalling temp_mig, as a backup of the links:
	bench --site <site> execute retail_store.external_pos_id_link.export_id_link_mapping
	"""
	out: dict = {"site": frappe.local.site, "fields": {}, "rows": {}}
	for doctype, fieldname in MAPPING:
		key = f"{doctype}.{fieldname}"
		if not _doctype_exists(doctype) or not frappe.db.has_column(doctype, fieldname):
			out["fields"][key] = "missing"
			continue
		rows = frappe.db.sql(
			f"select name, `{fieldname}` as external_id from `tab{doctype}` "
			f"where ifnull(`{fieldname}`, '') != '' order by name",
			as_dict=True,
		)
		out["fields"][key] = len(rows)
		out["rows"][key] = [[r.name, r.external_id] for r in rows]
	target = Path(path) if path else Path(
		frappe.get_site_path("private", "files", "external_pos_id_link_mapping.json")
	)
	target.write_text(json.dumps(out, indent=1, default=str) + "\n")
	summary = {"file": str(target), "counts": out["fields"]}
	print(json.dumps(summary, indent=1))
	return summary
