"""Ask for the stores after Retail Store is installed, and create what each one needs."""

import frappe
from frappe import _
from frappe.utils.nestedset import get_descendants_of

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
def create_stores(stores: str | list, company: str | None = None):
	"""Create the outlets, all or none, with their warehouse, branch and address."""
	frappe.only_for("System Manager")

	rows = [frappe._dict(row) for row in frappe.parse_json(stores) or []]
	if not rows:
		frappe.throw(_("Add at least one store."))
	validate_rows(rows)

	group = get_group()
	if not group:
		if not company:
			frappe.throw(_("Choose the company that owns the stores."))
		ensure_retail_warehouse_group(company)
		group = get_group()
	if not group:
		frappe.throw(_("Choose the Outlet Warehouse Group in Retail Store Settings first."))

	company = frappe.db.get_value("Warehouse", group, "company")
	return [create_store(row, group, company) for row in rows]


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
	warehouse = row.warehouse or get_or_create_warehouse(row.store_name, group, company)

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

	return (
		frappe.get_doc(
			{
				"doctype": "Store Outlets",
				"outlet_name": row.store_name,
				"outlet_address": address.name,
				"branch": row.store_name,
				"warehouse": warehouse,
				"status": "Open",
				"show_in_shift_schedule": 1,
			}
		)
		.insert()
		.name
	)


def get_or_create_warehouse(store_name, group, company):
	existing = frappe.db.get_value("Warehouse", {"warehouse_name": store_name, "company": company}, "name")
	if not existing:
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

	if existing not in get_descendants_of("Warehouse", group, ignore_permissions=True):
		frappe.throw(
			_("Warehouse {0} already exists outside {1}. Change its Parent Warehouse to {1}, or use another store name.").format(
				frappe.bold(existing), frappe.bold(group)
			)
		)
	return existing
