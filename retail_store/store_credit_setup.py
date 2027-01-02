"""One-click setup of store credit, started from Retail Store Settings.

Nothing here runs on install or upgrade: accounts are only added when a person asks.
"""

import frappe
from frappe import _

NAME = "Store Credit"
OFFSET_NAME = "Store Credit Given"


@frappe.whitelist(methods=["POST"])
def set_up_store_credit(company: str) -> dict:
	"""Create or reuse the payment method and its accounts, and offer it on the company's tills."""
	frappe.has_permission("Retail Store Settings", "write", throw=True)
	for doctype in ("Account", "Mode of Payment", "POS Profile"):
		frappe.has_permission(doctype, "create", throw=True)
	frappe.has_permission("Company", "read", doc=company, throw=True)

	settings = frappe.get_doc("Retail Store Settings")
	mode = _ensure_mode(settings.store_credit_mode_of_payment or NAME, company)
	settings.store_credit_mode_of_payment = mode
	if not settings.store_credit_offset_account:
		settings.store_credit_offset_account = _ensure_account(company, OFFSET_NAME, "Expense", "Indirect Expenses")
	settings.save()
	return {
		"mode_of_payment": mode,
		"account": frappe.db.get_value(
			"Mode of Payment Account", {"parent": mode, "company": company}, "default_account"
		),
		"offset_account": settings.store_credit_offset_account,
		"pos_profiles": _add_to_tills(mode, company),
	}


def _ensure_mode(name, company):
	if frappe.db.exists("Mode of Payment", name):
		doc = frappe.get_doc("Mode of Payment", name)
	else:
		doc = frappe.new_doc("Mode of Payment")
		doc.mode_of_payment = name
		doc.type = "General"
	row = next((row for row in doc.accounts if row.company == company), None)
	if not row:
		# ERPNext only takes Bank, Cash or Receivable accounts here. Receivable needs a
		# party that its till posting doesn't pass, so this liability is typed as Bank,
		# like a credit card account.
		account = _ensure_account(company, NAME, "Liability", "Current Liabilities", account_type="Bank")
		doc.append("accounts", {"company": company, "default_account": account})
	doc.enabled = 1
	doc.save()
	return doc.name


def _ensure_account(company, account_name, root_type, parent_name, account_type=None, ignore_permissions=False):
	existing = frappe.db.get_value(
		"Account",
		{"company": company, "account_name": account_name},
		["name", "root_type", "is_group", "account_type"],
		as_dict=True,
	)
	if existing:
		if existing.is_group or existing.root_type != root_type or (existing.account_type or None) != account_type:
			frappe.throw(
				_("Account {0} already exists but can't be used for this. Rename it, then try again.").format(
					frappe.bold(existing.name)
				)
			)
		return existing.name

	filters = {"company": company, "is_group": 1, "root_type": root_type}
	parent = frappe.db.get_value("Account", {**filters, "account_name": parent_name}) or frappe.db.get_value(
		"Account", {**filters, "parent_account": ["is", "set"]}, order_by="lft asc"
	) or frappe.db.get_value("Account", filters, order_by="lft asc")
	if not parent:
		frappe.throw(_("{0} has no {1} account group.").format(company, _(root_type)))
	return (
		frappe.get_doc(
			{
				"doctype": "Account",
				"account_name": account_name,
				"parent_account": parent,
				"company": company,
				"account_type": account_type,
			}
		)
		.insert(ignore_permissions=ignore_permissions)
		.name
	)


def _add_to_tills(mode, company):
	profiles = frappe.get_all("POS Profile", filters={"company": company, "disabled": 0}, pluck="name")
	for name in profiles:
		profile = frappe.get_doc("POS Profile", name)
		row = next((row for row in profile.payments if row.mode_of_payment == mode), None)
		if row and row.allow_in_returns:
			continue
		if not row:
			row = profile.append("payments", {"mode_of_payment": mode})
		row.allow_in_returns = 1
		profile.save()
	return profiles
