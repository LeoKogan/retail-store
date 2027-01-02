"""One-click gift card payment method, same pattern as store credit."""

import frappe
from frappe import _

NAME = "Gift Card"
EXPIRED_NAME = "Expired Gift Card"


@frappe.whitelist(methods=["POST"])
def set_up_gift_cards(company: str) -> dict:
	frappe.has_permission("Retail Store Settings", "write", throw=True)
	settings = frappe.get_doc("Retail Store Settings")
	mode = _ensure_mode(settings.gift_card_mode_of_payment or NAME, company)
	from retail_store.pos.gift_card_sales import ensure_item

	item = ensure_item()
	settings.reload()
	expired = _ensure_mode(settings.expired_gift_card_mode_of_payment or EXPIRED_NAME, company)
	settings.gift_card_mode_of_payment = mode
	settings.expired_gift_card_mode_of_payment = expired
	settings.save()
	_add_to_tills(mode, company)
	_add_to_tills(expired, company)
	return {"mode_of_payment": mode, "expired_mode_of_payment": expired, "item": item}


def _ensure_mode(name, company):
	if frappe.db.exists("Mode of Payment", name):
		doc = frappe.get_doc("Mode of Payment", name)
	else:
		doc = frappe.new_doc("Mode of Payment")
		doc.mode_of_payment = name
		doc.type = "General"
	row = next((row for row in doc.accounts if row.company == company), None)
	if not row:
		account = _ensure_account(company, name)
		doc.append("accounts", {"company": company, "default_account": account})
	doc.enabled = 1
	doc.save()
	return doc.name


def _ensure_account(company, account_name):
	existing = frappe.db.get_value("Account", {"company": company, "account_name": account_name}, "name")
	if existing:
		return existing
	parent = frappe.db.get_value(
		"Account", {"company": company, "account_name": "Current Liabilities", "is_group": 1}, "name"
	) or frappe.db.get_value("Account", {"company": company, "root_type": "Liability", "is_group": 1}, "name")
	return (
		frappe.get_doc(
			{
				"doctype": "Account",
				"account_name": account_name,
				"company": company,
				"parent_account": parent,
				"root_type": "Liability",
				"account_type": "Bank",
				"is_group": 0,
			}
		)
		.insert(ignore_permissions=True)
		.name
	)


def _add_to_tills(mode, company):
	for profile in frappe.get_all("POS Profile", filters={"company": company}, pluck="name"):
		doc = frappe.get_doc("POS Profile", profile)
		if any(row.mode_of_payment == mode for row in doc.payments):
			continue
		doc.append("payments", {"mode_of_payment": mode, "default": 0})
		doc.save(ignore_permissions=True)
