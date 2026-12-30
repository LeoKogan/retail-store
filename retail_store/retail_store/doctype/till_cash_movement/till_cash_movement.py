from frappe.model.document import Document

from retail_store.pos import till_cash


class TillCashMovement(Document):
	"""Submittable log of cash added to or removed from an open POS till.

	On submit, posts a Cash Entry Journal Entry between the till's cash account
	and the contra account. On cancel, cancels that Journal Entry.
	"""

	def validate(self):
		till_cash.validate_movement(self)

	def before_submit(self):
		till_cash.validate_movement_for_submit(self)

	def on_submit(self):
		je_name = till_cash.create_journal_entry(self)
		self.db_set("journal_entry", je_name)

	def before_cancel(self):
		till_cash.check_manager_role()

	def on_cancel(self):
		till_cash.cancel_journal_entry(self)
