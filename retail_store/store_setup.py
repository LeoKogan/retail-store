"""Ask for the stores after Retail Store is installed, and create what each one needs.

The registers (POS Profiles) are in register_setup.py.
"""

import frappe
from frappe import _
from frappe.utils import cint
from frappe.utils.nestedset import get_descendants_of

from retail_store import register_setup
from retail_store.install import ensure_retail_warehouse_group


def extend_bootinfo(bootinfo):
	"""Tell the desk to ask for the stores while the site has none."""
	bootinfo.retail_store_needs_stores = needs_stores()


def needs_stores():
	return bool(
		"System Manager" in frappe.get_roles()
		and frappe.db.count("Company")
		and not frappe.db.count("Store Outlets")
	)


def get_group():
	return frappe.db.get_single_value("Retail Store Settings", "outlet_warehouse_group")


def get_free_warehouses(group):
	"""Store warehouses in the group that no outlet uses yet."""
	inside = get_descendants_of("Warehouse", group, ignore_permissions=True)
	if not inside:
		return []
	taken = frappe.get_all("Store Outlets", filters={"warehouse": ["is", "set"]}, pluck="warehouse")
	return frappe.get_all(
		"Warehouse",
		filters=[["name", "in", inside], ["name", "not in", taken or [""]], ["is_group", "=", 0], ["disabled", "=", 0]],
		fields=["name", "warehouse_name", "address_line_1", "city", "state"],
		order_by="warehouse_name",
	)


@frappe.whitelist()
def get_store_setup():
	frappe.only_for("System Manager")
	group = get_group()
	return {
		"needs_stores": needs_stores(),
		"group": group,
		"company": frappe.db.get_value("Warehouse", group, "company") if group else None,
		"companies": [] if group else frappe.get_all("Company", pluck="name", order_by="name"),
		"stores": [
			{
				"store_name": row.warehouse_name,
				"address_line1": row.address_line_1,
				"city": row.city,
				"state": row.state,
				"warehouse": row.name,
			}
			for row in (get_free_warehouses(group) if group else [])
		],
	}


@frappe.whitelist(methods=["POST"])
def create_stores(
	stores: str | list,
	company: str | None = None,
	registers: str | dict | None = None,
	preview: bool | int | str = False,
):
	"""Create the outlets with their warehouse, branch, address, register and accounts, all or none.

	`registers` holds the choices for the registers (see RegisterSetup). Without it, none are
	created. With `existing_stores` set, stores that were already there and have no register get
	one too. With `preview` set, nothing is written and the result lists what would be created.
	"""
	frappe.only_for("System Manager")
	preview = cint(preview)

	rows = [frappe._dict(row) for row in frappe.parse_json(stores) or []]
	registers = frappe._dict(frappe.parse_json(registers) or {})
	if not rows and not registers.existing_stores:
		frappe.throw(_("Add at least one store."))
	validate_rows(rows)

	group = get_group()
	if group:
		company = frappe.db.get_value("Warehouse", group, "company")
	if not company:
		frappe.throw(_("Choose the company that owns the stores."))
	if rows and not group and not preview:
		ensure_retail_warehouse_group(company)
		group = get_group()
		if not group:
			frappe.throw(_("Choose the Outlet Warehouse Group in Retail Store Settings first."))

	needing = []
	if registers.existing_stores:
		needing = [row for row in register_setup.get_stores_without_register(company) if row.warehouse]

	new_warehouses = []
	for row in rows:
		row.warehouse = row.warehouse or find_warehouse(row.store_name, group, company)
		if not row.warehouse:
			new_warehouses.append(row.store_name)
	if preview:
		created = [frappe._dict(name=row.store_name, warehouse=row.warehouse) for row in rows]
	else:
		created = [create_store(row, group, company) for row in rows]

	result = {
		"Store Outlets": [outlet.name for outlet in created],
		"Warehouse": new_warehouses,
		"kept": [],
		"stops_rounding": False,
	}
	if registers:
		setup = register_setup.RegisterSetup(company, registers, preview=preview)
		setup.run([*needing, *created])
		result.update(setup.new, kept=setup.kept, stops_rounding=setup.stops_rounding)
	if not preview:
		from retail_store.till_cash_setup import ensure_split_reasons, setup_company_till_cash

		ensure_split_reasons()
		result["Till Cash"] = setup_company_till_cash(company)
	return result


def validate_rows(rows):
	seen = set()
	for idx, row in enumerate(rows, 1):
		for field in ("store_name", "address_line1", "city", "state", "warehouse"):
			row[field] = (row.get(field) or "").strip()
		for field, label in (
			("store_name", _("Store Name")),
			("address_line1", _("Street Address")),
			("city", _("City")),
		):
			if not row[field]:
				frappe.throw(_("Row {0}: fill in {1}.").format(idx, frappe.bold(label)))
		if row.store_name.lower() in seen:
			frappe.throw(_("{0} is in the list twice.").format(frappe.bold(row.store_name)))
		seen.add(row.store_name.lower())
		if frappe.db.exists("Store Outlets", row.store_name):
			frappe.throw(_("There is already an outlet named {0}.").format(frappe.bold(row.store_name)))


def create_store(row, group, company):
	warehouse = row.warehouse or create_warehouse(row.store_name, group, company)

	if not frappe.db.exists("Branch", row.store_name):
		frappe.get_doc({"doctype": "Branch", "branch": row.store_name}).insert()

	address = frappe.get_doc(
		{
			"doctype": "Address",
			"address_title": row.store_name,
			"address_type": "Shop",
			"address_line1": row.address_line1,
			"city": row.city,
			"state": row.state,
			"country": frappe.db.get_value("Company", company, "country"),
			"links": [{"link_doctype": "Warehouse", "link_name": warehouse}],
		}
	).insert()

	return frappe.get_doc(
		{
			"doctype": "Store Outlets",
			"outlet_name": row.store_name,
			"outlet_address": address.name,
			"branch": row.store_name,
			"warehouse": warehouse,
			"status": "Open",
			"show_in_shift_schedule": 1,
		}
	).insert()


def create_warehouse(store_name, group, company):
	return (
		frappe.get_doc(
			{
				"doctype": "Warehouse",
				"warehouse_name": store_name,
				"company": company,
				"parent_warehouse": group,
			}
		)
		.insert()
		.name
	)


def find_warehouse(store_name, group, company):
	"""The warehouse with the store's name, if there is one. It has to be in the group."""
	existing = frappe.db.get_value("Warehouse", {"warehouse_name": store_name, "company": company}, "name")
	if not existing:
		return None
	if not group or existing not in get_descendants_of("Warehouse", group, ignore_permissions=True):
		group = group or "Retail"
		frappe.throw(
			_("Warehouse {0} already exists outside {1}. Change its Parent Warehouse to {1}, or use another store name.").format(
				frappe.bold(existing), frappe.bold(group)
			)
		)
	return existing
