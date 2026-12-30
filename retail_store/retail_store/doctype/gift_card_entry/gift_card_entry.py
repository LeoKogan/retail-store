import frappe
from frappe.model.document import Document
from frappe.utils import flt, today

from retail_store.pos.gift_cards import get_balance


class GiftCardEntry(Document):
	"""Ledger line for a gift card. Balance is the sum of submitted entries."""

	def validate(self):
		self.posting_date = self.posting_date or today()
		self.amount = flt(self.amount, 2)
		if not self.amount:
			frappe.throw(frappe._("Enter an amount."))
		if self.entry_type == "Redeem" and self.amount > 0:
			self.amount = -self.amount
		balance = get_balance(self.gift_card) + (0 if self.docstatus == 1 else self.amount)
		if balance < -0.009:
			frappe.throw(frappe._("This gift card does not have enough balance."))
		self.balance_after = balance
