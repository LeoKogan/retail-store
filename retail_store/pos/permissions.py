"""Rights that store staff need to use the till, and nothing more.

ERPNext has no cashier role. Its own route is Accounts User, Sales Manager and Sales
Master Manager together, which also opens the accounts and price lists. Here the store
roles get the till rights directly.

They are added once: on install, and by a patch on sites that already have the app. If
someone changes them in Role Permissions Manager afterwards, updates leave that alone.
"""

import frappe
from frappe.permissions import add_permission, update_permission_property
from frappe.utils import add_to_date

# Store Associate comes from the consignment app, so a site may not have it.
CONSIGNMENT_ROLE = "Store Associate"
TILL_ROLES = ("Sales Associate", "Store Manager", "Sales Store Manager", CONSIGNMENT_ROLE)

READ = ("select", "read")
SELL = (*READ, "write", "create", "submit", "print", "email")

TILL_RIGHTS = {
	"POS Profile": READ,
	"POS Settings": READ,
	"POS Opening Entry": (*READ, "write", "create", "submit"),
	"POS Closing Entry": (*READ, "write", "create", "submit"),
	"Sales Invoice": SELL,
	"POS Invoice": READ,  # Recent Orders lists both kinds of invoice
	"Customer": (*READ, "write", "create"),
	"Item": READ,
	"Item Price": READ,  # scanning a barcode reads the price with the cashier's rights
	"Company": READ,
	"Mode of Payment": READ,
	"Sales Taxes and Charges Template": READ,
	"Loyalty Program": READ,
	"Stock Settings": ("read",),  # some ERPNext versions read "allow negative stock" when the till opens
	# Select only: the sale can use them, but staff can't open them. Read on Account
	# would also show every account's balance, so pos_register.js asks for the one
	# detail the till needs, get_account_currency below.
	"Account": ("select",),
	"Cost Center": ("select",),
	"Customer Group": ("select",),
	"Territory": ("select",),
	"Warehouse": ("select",),
}


# Rights a new Custom DocPerm row has ticked by default.
DEFAULT_RIGHTS = ("read", "export")

ALL_RIGHTS = (
	"select", "read", "write", "create", "delete", "submit", "cancel", "amend",
	"print", "email", "report", "import", "export", "share",
)  # fmt: skip


def till_roles():
	return [role for role in TILL_ROLES if frappe.db.exists("Role", role)]


def grant_till_rights(doctypes=None, roles=None):
	roles = roles or till_roles()
	for doctype in doctypes or TILL_RIGHTS:
		rights = TILL_RIGHTS[doctype]
		for role in roles:
			if not _rule(doctype, role):
				add_permission(doctype, role, 0, rights[0])
				for right in DEFAULT_RIGHTS:
					if right not in rights:
						update_permission_property(doctype, role, 0, right, 0, validate=False)
			for right in rights:
				update_permission_property(doctype, role, 0, right, 1, validate=False)
	hide_desk_pos(roles)


def grant_store_associate(app_name=None):
	"""Also runs after another app is installed, because that may be what adds the role."""
	if not frappe.db.exists("Role", CONSIGNMENT_ROLE):
		return
	if not _rule("POS Opening Entry", CONSIGNMENT_ROLE):
		grant_till_rights(roles=[CONSIGNMENT_ROLE])


def clear_unasked_export():
	"""The first version of these rights also ticked Export. Untick it, but only on rules
	that patch created and nobody has changed since. A rule that was there before it, or
	that a manager changed, keeps its Export."""
	ran_at = frappe.db.get_value("Patch Log", {"patch": "retail_store.patches.v0_6.grant_till_rights"}, "creation")
	if not ran_at:
		return  # installed new, without that version
	made_after = add_to_date(ran_at, minutes=-5)
	for doctype, rights in TILL_RIGHTS.items():
		for role in TILL_ROLES:
			rule = _rule(doctype, role)
			if rule and rule.creation >= made_after and {right for right in ALL_RIGHTS if rule.get(right)} == {*rights, "export"}:
				update_permission_property(doctype, role, 0, "export", 0, validate=False)


def _rule(doctype, role):
	return frappe.db.get_value(
		"Custom DocPerm",
		{"parent": doctype, "role": role, "permlevel": 0, "if_owner": 0},
		["name", "creation", *(f"`{right}`" for right in ALL_RIGHTS)],
		as_dict=True,
	)


@frappe.whitelist()
def get_account_currency(pos_profile: str, account: str) -> str | None:
	"""Currency of the customer's account on a sale, for staff who can't read Accounts."""
	from erpnext.selling.page.point_of_sale.point_of_sale import check_pos_profile_access

	if not pos_profile:
		frappe.throw(frappe._("Choose a POS Profile."))
	check_pos_profile_access(pos_profile)
	company = frappe.db.get_value("POS Profile", pos_profile, "company")
	return frappe.db.get_value(
		"Account", {"name": account, "company": company, "account_type": "Receivable"}, "account_currency"
	)


def hide_desk_pos_tiles():
	"""ERPNext's standard workspaces link to the Desk POS. Remove those links; the page itself stays for managers."""
	for doctype in ("Workspace Shortcut", "Workspace Link"):
		if frappe.db.table_exists(doctype):
			frappe.db.delete(doctype, {"link_to": "point-of-sale"})
			if frappe.db.has_column(doctype, "url"):  # Workspace Link has none
				frappe.db.delete(doctype, {"url": ("in", ["/app/point-of-sale", "/desk/point-of-sale"])})


def hide_desk_pos(roles):
	"""Store staff sell on the web register, so take them off the Desk Point of Sale page."""
	page = "point-of-sale"
	name = frappe.db.get_value("Custom Role", {"page": page})
	if name:
		doc = frappe.get_doc("Custom Role", name)
	else:
		doc = frappe.new_doc("Custom Role", page=page)
		for row in frappe.get_doc("Page", page).roles:
			doc.append("roles", {"role": row.role})
	doc.set("roles", [row for row in doc.roles if row.role not in roles])
	doc.save(ignore_permissions=True)
