import frappe
from frappe import _
from frappe.model.document import Document


class TillCashReason(Document):
	"""Setup record for till cash in/out reasons and their default contra accounts per company."""

	def before_import(self):
		"""Preserve site-configured account mappings and choices when a reason is imported again."""
		if self.name and frappe.db.exists("Till Cash Reason", self.name):
			old = frappe.get_doc("Till Cash Reason", self.name)
			self.set("default_accounts", [])
			for row in old.get("default_accounts") or []:
				self.append("default_accounts", {"company": row.company, "contra_account": row.contra_account})
			for field in ("enabled", "requires_note", "requires_note_or_receipt"):
				self.set(field, old.get(field))

	def validate(self):
		if self.direction not in ("In", "Out"):
			frappe.throw(_("Direction must be In or Out."))

		seen_companies = set()
		for row in self.get("default_accounts") or []:
			if row.company in seen_companies:
				frappe.throw(
					_("Company {0} is listed more than once in Default Contra Accounts.").format(row.company)
				)
			seen_companies.add(row.company)
			if row.contra_account:
				account = frappe.db.get_value(
					"Account", row.contra_account, ["company", "is_group"], as_dict=True
				)
				if not account:
					frappe.throw(_("Account {0} does not exist.").format(row.contra_account))
				if account.company != row.company:
					frappe.throw(
						_("Account {0} does not belong to company {1}.").format(
							row.contra_account, row.company
						)
					)
				if account.is_group:
					frappe.throw(
						_("Account {0} is a group account. Choose a ledger account instead.").format(
							row.contra_account
						)
					)
