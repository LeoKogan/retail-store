"""Set up the accountant-approved accounts and editable defaults for till cash.

Existing mappings are never overwritten. Change them on Till Cash Reason, or change
the per-company fallback in Retail Store Settings.
"""

import json
import re

import frappe
from frappe import _

LEGACY_REASON = "Bank deposit / remove to safe"

# Account name -> root type, account type, preferred parent groups, explanation.
ACCOUNTS = {
	"Cash In Transit": (
		"Asset", "", ("Current Assets",),
		"Cash moving between the till and the bank: bank deposits and change collected from the bank.",
	),
	"Cash in Safe": (
		"Asset", "Cash", ("Cash In Hand", "Cash in Hand", "Current Assets"),
		"Physical cash held in the store safe: cash removed from the till and cash used to top up the till.",
	),
	"Petty Cash Clearing": (
		"Asset", "", ("Current Assets",),
		"Temporary clearing account for petty cash paid from the till, to be classified from the receipt or note.",
	),
	"Shareholder Loan": (
		"Liability", "", ("Current Liabilities", "Loans (Liabilities)", "Non-Current Liabilities"),
		"Liability recording owner withdrawals from the till as amounts related to the shareholder.",
	),
	"Cash Suspense": (
		"Liability", "", ("Current Liabilities", "Temporary Accounts"),
		"Suspense account for other till cash movements awaiting classification; also the default till cash fallback.",
	),
}

REASON_ACCOUNTS = {
	"Bank deposit": "Cash In Transit",
	"Remove to safe": "Cash in Safe",
	"Float top-up": "Cash in Safe",
	"Change from bank": "Cash In Transit",
	"Petty cash expense": "Petty Cash Clearing",
	"Owner withdrawal": "Shareholder Loan",
	"Other (In)": "Cash Suspense",
	"Other (Out)": "Cash Suspense",
}

# Reuse existing accounts with an equivalent meaning before creating a new one.
ALIASES = {
	"Cash in Safe": ("Safe", "Safe Cash", "Cash Safe"),
	"Shareholder Loan": ("Shareholders Loan", "Shareholder Loans", "Shareholders' Loan", "Shareholder's Loan"),
}


def ensure_split_reasons():
	"""Create the new reasons and retire the old combined one without losing history."""
	if not frappe.db.exists("DocType", "Till Cash Reason"):
		return
	with open(frappe.get_app_path("retail_store", "seed_data", "till_cash_reason.json"), encoding="utf-8") as f:
		reasons = json.load(f)
	for reason in reasons:
		if not frappe.db.exists("Till Cash Reason", reason["name"]):
			frappe.get_doc(dict(reason)).insert(ignore_permissions=True)
	if frappe.db.exists("Till Cash Reason", LEGACY_REASON):
		# Historical movements keep pointing to this record. The combined reason does
		# not say whether an old movement was a bank deposit or a transfer to the safe.
		frappe.db.set_value("Till Cash Reason", LEGACY_REASON, "enabled", 0)
	if frappe.db.exists("Till Cash Reason", "Petty cash expense"):
		frappe.db.set_value("Till Cash Reason", "Petty cash expense", "requires_note_or_receipt", 1)


def _normal(value):
	return re.sub(r"[^a-z0-9]", "", str(value or "").lower())


def _parent(company, name):
	root_type, _account_type, preferred, _comment = ACCOUNTS[name]
	groups = frappe.get_all(
		"Account",
		filters={"company": company, "root_type": root_type, "is_group": 1},
		fields=["name", "account_name", "parent_account"],
		order_by="lft asc",
		limit_page_length=0,
	)
	for wanted in preferred:
		for group in groups:
			if _normal(group.get("account_name")) == _normal(wanted):
				return group.get("name")
	for group in groups:
		if not group.get("parent_account"):
			return group.get("name")
	return None


def setup_company_till_cash(company: str) -> dict:
	"""Create missing approved accounts and fill only blank mappings for one company."""
	result = {"created_accounts": [], "mapped_reasons": [], "missing": []}
	if not frappe.db.exists("DocType", "Till Cash Reason"):
		return result
	abbr = frappe.db.get_value("Company", company, "abbr")
	if not abbr:
		return result

	existing = frappe.get_all(
		"Account",
		filters={"company": company},
		fields=["name", "account_name", "root_type", "account_type", "is_group", "disabled"],
		limit_page_length=0,
	)
	resolved = {}
	for name, (root_type, account_type, _parents, comment) in ACCOUNTS.items():
		wanted = [name, *ALIASES.get(name, ())]
		found = None
		conflict = False
		for candidate in wanted:
			for account in existing:
				if (
					str(account.get("name") or "").casefold() == f"{candidate} - {abbr}".casefold()
					or _normal(account.get("account_name")) == _normal(candidate)
				):
					if (
						account.get("is_group")
						or account.get("disabled")
						or account.get("root_type") != root_type
						or (name == "Cash in Safe" and account.get("account_type") != "Cash")
					):
						conflict = True
						continue
					found = account.get("name")
					break
			if found:
				break
		if not found and not conflict:
			parent = _parent(company, name)
			if parent:
				doc = frappe.get_doc(
					{
						"doctype": "Account",
						"account_name": name,
						"company": company,
						"parent_account": parent,
						"root_type": root_type,
						"account_type": account_type,
						"is_group": 0,
					}
				).insert(ignore_permissions=True)
				found = doc.name
				doc.add_comment("Comment", comment)
				result["created_accounts"].append(found)
		if found:
			resolved[name] = found
		else:
			result["missing"].append(name)

	for reason, account_name in REASON_ACCOUNTS.items():
		if not frappe.db.exists("Till Cash Reason", reason):
			continue
		current = frappe.db.get_value(
			"Till Cash Reason Account",
			{"parent": reason, "parenttype": "Till Cash Reason", "company": company},
			"contra_account",
		)
		if current:
			continue
		account = resolved.get(account_name)
		if not account:
			continue
		doc = frappe.get_doc("Till Cash Reason", reason)
		rows = [row for row in (doc.get("default_accounts") or []) if row.get("company") == company]
		if rows:
			rows[0].contra_account = account
		else:
			doc.append("default_accounts", {"company": company, "contra_account": account})
		doc.save(ignore_permissions=True)
		result["mapped_reasons"].append(reason)

	suspense = resolved.get("Cash Suspense")
	if suspense and frappe.db.exists("DocType", "Till Cash Fallback Account"):
		current = frappe.db.get_value(
			"Till Cash Fallback Account",
			{"parent": "Retail Store Settings", "parenttype": "Retail Store Settings", "company": company},
			"contra_account",
		)
		if not current:
			# Only add the settings row; leave every other setting untouched.
			settings = frappe.get_doc("Retail Store Settings")
			rows = [
				row for row in (settings.get("default_till_cash_contra_accounts") or [])
				if row.get("company") == company
			]
			if rows:
				rows[0].contra_account = suspense
			else:
				settings.append("default_till_cash_contra_accounts", {"company": company, "contra_account": suspense})
			settings.flags.ignore_permissions = True
			settings.save(ignore_permissions=True)
	return result


def setup_all_till_cash():
	ensure_split_reasons()
	for company in frappe.get_all("Company", pluck="name"):
		# A company without a chart of accounts is not ready for till cash setup.
		if not frappe.db.exists("Account", {"company": company, "is_group": 1}):
			continue
		savepoint = "retail_till_cash_setup"
		frappe.db.savepoint(savepoint)
		try:
			setup_company_till_cash(company)
		except Exception:
			frappe.db.rollback(save_point=savepoint)
			frappe.log_error(title=f"Till cash account setup: {company}")


@frappe.whitelist(methods=["POST"])
def fill_till_cash_accounts(company: str):
	"""Fill missing till cash accounts and mappings from Retail Store Settings."""
	if frappe.session.user != "Administrator" and not set(frappe.get_roles()).intersection(
		{"System Manager", "Store Manager"}
	):
		frappe.throw(_("Only a Store Manager or System Manager can set up till cash accounts."), frappe.PermissionError)
	if not company or not frappe.db.exists("Company", company):
		frappe.throw(_("Choose a company."))
	frappe.has_permission("Company", "read", doc=company, throw=True)
	ensure_split_reasons()
	return setup_company_till_cash(company)
