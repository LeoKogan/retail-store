"""Clean-up for sites that already had the staff portal installed.

1. The old /cashier-close calculator is replaced by the bill/coin count in the
   POS (Open/Close Register). Delete its Web Page and every menu entry that
   points at it. Fixtures stop shipping it, but fixtures never delete records.
2. "Store Sales Manager" was a duplicate of "Sales Store Manager". Fold it
   into "Sales Store Manager": users, permissions and every other link move
   over (Frappe's rename with merge), then duplicate role rows are removed.
"""

import frappe

OLD_ROUTE = "/cashier-close"
OLD_ROLE = "Store Sales Manager"
NEW_ROLE = "Sales Store Manager"


def execute():
	remove_cashier_close()
	merge_roles()


def remove_cashier_close():
	if frappe.db.exists("Web Page", "cashier-close"):
		frappe.delete_doc("Web Page", "cashier-close", ignore_permissions=True, force=True)

	for doctype in ("Portal Menu Item", "Website Sidebar Item", "Top Bar Item"):
		if frappe.db.table_exists(doctype):
			frappe.db.delete(doctype, {"route" if doctype != "Top Bar Item" else "url": OLD_ROUTE})

	if frappe.db.table_exists("Workspace Shortcut"):
		frappe.db.delete("Workspace Shortcut", {"url": OLD_ROUTE})


def merge_roles():
	if not frappe.db.exists("Role", OLD_ROLE):
		return

	if not frappe.db.exists("Role", NEW_ROLE):
		frappe.rename_doc("Role", OLD_ROLE, NEW_ROLE, force=True, show_alert=False)
		return

	frappe.rename_doc("Role", OLD_ROLE, NEW_ROLE, merge=True, force=True, show_alert=False)

	# A user who had both roles now has NEW_ROLE twice: keep one row.
	rows = frappe.get_all(
		"Has Role",
		filters={"role": NEW_ROLE},
		fields=["name", "parent", "parenttype"],
		order_by="creation asc",
	)
	seen = set()
	for row in rows:
		key = (row.parenttype, row.parent)
		if key in seen:
			frappe.db.delete("Has Role", {"name": row.name})
		else:
			seen.add(key)

	frappe.clear_cache()
