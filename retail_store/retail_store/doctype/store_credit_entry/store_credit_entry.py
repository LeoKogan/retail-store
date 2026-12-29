import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import flt, today

from retail_store import store_credit


class StoreCreditEntry(Document):
	"""One line in a customer's store credit ledger. The balance is the sum of these."""

	def validate(self):
		if not self.flags.made_by_system:
			self.reset_system_fields()
		self.customer_name = frappe.db.get_value("Customer", self.customer, "customer_name")
		self.amount = flt(self.amount, 2)
		self.posting_date = self.posting_date or today()
		if not self.amount:
			frappe.throw(_("Enter an amount. Use a minus sign to take credit away."))
		if self.amount > 0 and not self.flags.reversal and store_credit.is_walk_in_customer(self.customer):
			frappe.throw(
				_("{0} is the walk-in customer of a till, so it can't hold store credit. Choose the customer's own record.").format(
					frappe.bold(self.customer)
				)
			)
		if self.posts_to_accounts():
			self.set_offset_account()

	def reset_system_fields(self):
		"""An entry typed by a person can't pass itself off as a sale or a payout."""
		self.entry_type = "Added" if flt(self.amount) > 0 else "Removed"
		self.reference_doctype = self.reference_name = self.journal_entry = None
		self.balance_after = 0
		if not (self.remarks or "").strip():
			frappe.throw(_("Enter a reason in Remarks."))

	def posts_to_accounts(self):
		return self.flags.post_to_accounts is not False

	def set_offset_account(self):
		credit_account = store_credit.get_credit_account(self.company)
		self.offset_account = self.offset_account or frappe.db.get_single_value(
			store_credit.SETTINGS, "store_credit_offset_account"
		)
		if not self.offset_account:
			frappe.throw(
				_("Choose the Store Credit Offset Account in Retail Store Settings."),
				title=_("Store credit is not set up"),
			)
		account = frappe.db.get_value(
			"Account", self.offset_account, ["company", "is_group", "account_type"], as_dict=True
		)
		if account.company != self.company:
			frappe.throw(_("Account {0} doesn't belong to {1}.").format(self.offset_account, self.company))
		if account.is_group or account.account_type in ("Receivable", "Payable") or self.offset_account == credit_account:
			frappe.throw(_("Account {0} can't be used as the offset account.").format(self.offset_account))

	def before_submit(self):
		balance = store_credit.lock_balance(self.customer, self.company)
		if self.amount < 0:
			store_credit._check_enough(self.customer, self.company, -self.amount, balance)
		self.balance_after = flt(balance + self.amount, 2)

	def on_submit(self):
		if self.posts_to_accounts():
			self.db_set("journal_entry", self.make_journal_entry())

	def make_journal_entry(self):
		credit_account = store_credit.get_credit_account(self.company)
		cost_center = frappe.get_cached_value("Company", self.company, "cost_center")
		amount = abs(self.amount)
		debit, credit = self.offset_account, credit_account
		if self.amount < 0:
			debit, credit = credit, debit
		entry = frappe.get_doc(
			{
				"doctype": "Journal Entry",
				"voucher_type": "Journal Entry",
				"company": self.company,
				"posting_date": self.posting_date,
				"user_remark": _("Store credit {0} for {1}. {2}").format(
					self.name, self.customer, self.remarks or ""
				).strip(),
				"accounts": [
					{"account": debit, "debit_in_account_currency": amount, "cost_center": cost_center},
					{"account": credit, "credit_in_account_currency": amount, "cost_center": cost_center},
				],
			}
		)
		entry.flags.ignore_permissions = True
		entry.insert()
		entry.submit()
		return entry.name

	def before_cancel(self):
		frappe.throw(_("Store credit entries can't be cancelled. Add an opposite entry instead."))
