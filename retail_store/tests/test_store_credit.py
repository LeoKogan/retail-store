"""Store credit against a real site: bench --site <site> run-tests --module retail_store.tests.test_store_credit

Everything is created in its own company and rolled back.
"""

import unittest

try:
	import frappe
	from frappe.tests import IntegrationTestCase
except ImportError as error:
	raise unittest.SkipTest("needs a bench") from error

from frappe.utils import flt, today

from retail_store import store_credit
from retail_store.store_credit_setup import set_up_store_credit

COMPANY = "Store Credit Test Co"
ITEM = "Store Credit Test Item"
WALK_IN = "Store Credit Walk-in"


class TestStoreCredit(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		frappe.set_user("Administrator")
		cls.settings("POS Invoice")
		frappe.db.set_single_value(store_credit.SETTINGS, {"store_credit_mode_of_payment": None, "store_credit_offset_account": None})
		frappe.get_doc(
			doctype="Company", company_name=COMPANY, abbr="SCTC", default_currency="CAD", country="Canada"
		).insert()
		cls.walk_in = cls.make_customer(WALK_IN)
		frappe.get_doc(
			doctype="Item", item_code=ITEM, item_group=frappe.db.get_value("Item Group", {"is_group": 0}), stock_uom="Nos", is_stock_item=0
		).insert()
		cls.cash_account = frappe.db.get_value("Account", {"company": COMPANY, "account_type": "Cash", "is_group": 0})
		cls.profile = frappe.get_doc(
			doctype="POS Profile",
			__newname="Store Credit Test Till",
			company=COMPANY,
			customer=cls.walk_in,
			currency="CAD",
			selling_price_list="Standard Selling",
			warehouse=frappe.db.get_value("Warehouse", {"company": COMPANY, "is_group": 0}),
			write_off_account=frappe.db.get_value("Account", {"company": COMPANY, "root_type": "Expense", "is_group": 0}),
			write_off_cost_center=frappe.db.get_value("Company", COMPANY, "cost_center"),
			account_for_change_amount=cls.cash_account,
			payments=[{"mode_of_payment": "Cash", "default": 1}],
		).insert().name
		cls.setup = set_up_store_credit(COMPANY)
		frappe.get_doc(
			doctype="POS Opening Entry", company=COMPANY, pos_profile=cls.profile, user=frappe.session.user, period_start_date=frappe.utils.now(), posting_date=today(),
			balance_details=[{"mode_of_payment": "Cash", "opening_amount": 0}],
		).insert().submit()

	@staticmethod
	def settings(invoice_type):
		frappe.db.set_single_value("POS Settings", "invoice_type", invoice_type)

	@staticmethod
	def make_customer(name):
		return frappe.get_doc(doctype="Customer", customer_name=name, customer_type="Individual").insert().name

	def setUp(self):
		self.customer = self.make_customer(frappe.generate_hash(length=10))
		self.settings("POS Invoice")

	def sale(self, total, credit=0, cash=0, customer=None, submit=True, doctype="POS Invoice", **values):
		doc = frappe.new_doc(doctype)
		doc.update(
			{"company": COMPANY, "pos_profile": self.profile, "customer": customer or self.customer, "is_pos": 1, "currency": "CAD", **values}
		)
		if doctype == "Sales Invoice":
			doc.is_created_using_pos = values.get("is_created_using_pos", 1)
		doc.append("items", {"item_code": ITEM, "qty": 1, "rate": total, "price_list_rate": total})
		doc.set_missing_values()
		doc.set("payments", [])
		for mode, amount in (("Cash", cash), ("Store Credit", credit)):
			if amount:
				doc.append("payments", {"mode_of_payment": mode, "amount": amount})
		doc.insert()
		if submit:
			doc.submit()
		return doc

	def give(self, amount, **values):
		return store_credit.add_credit(self.customer, amount, company=COMPANY, **values)

	def balance(self):
		return store_credit.get_balance(self.customer, COMPANY)

	def liability(self):
		"""What the accounts say is owed to customers."""
		rows = frappe.get_all(
			"GL Entry", filters={"account": self.setup["account"], "is_cancelled": 0}, fields=["debit", "credit"]
		)
		return flt(sum(r.credit - r.debit for r in rows), 2)

	def refund(self, sale, credit):
		module = frappe.get_module(f"erpnext.accounts.doctype.{frappe.scrub(sale.doctype)}.{frappe.scrub(sale.doctype)}")
		doc = module.make_sales_return(sale.name)
		if credit:
			doc.set("payments", [])
			doc.append("payments", {"mode_of_payment": "Store Credit", "amount": -credit})
		doc.insert()
		doc.submit()
		return doc

	# Setup

	def test_setup_can_run_twice(self):
		self.assertEqual(set_up_store_credit(COMPANY), self.setup)
		rows = [p for p in frappe.get_doc("POS Profile", self.profile).payments if p.mode_of_payment == "Store Credit"]
		self.assertEqual([1], [row.allow_in_returns for row in rows])
		self.assertEqual("Liability", frappe.db.get_value("Account", self.setup["account"], "root_type"))

	def test_payment_method_must_be_a_liability(self):
		settings = frappe.get_doc(store_credit.SETTINGS)
		settings.store_credit_mode_of_payment = "Cash"
		self.assertRaises(frappe.ValidationError, settings.save)

	# Adding and taking away

	def test_added_credit_is_owed_in_the_accounts(self):
		before = self.liability()
		self.give(50, remarks="Goodwill")
		self.give(-20)
		self.assertEqual(30, self.balance())
		self.assertEqual(30, flt(self.liability() - before, 2))

	def test_cannot_take_away_more_than_the_balance(self):
		self.give(10)
		self.assertRaisesRegex(frappe.ValidationError, "less than", self.give, -10.01)
		self.assertEqual(10, self.balance())

	def test_walk_in_customer_cannot_hold_credit(self):
		self.assertRaisesRegex(
			frappe.ValidationError, "walk-in", store_credit.add_credit, self.walk_in, 5, company=COMPANY
		)

	def test_typed_entry_needs_a_reason_and_cannot_pose_as_a_sale(self):
		values = dict(doctype=store_credit.ENTRY, customer=self.customer, company=COMPANY, amount=5)
		self.assertRaisesRegex(frappe.ValidationError, "reason", frappe.get_doc(values).insert)
		doc = frappe.get_doc(
			{**values, "remarks": "Goodwill", "entry_type": "Sale", "reference_doctype": "Customer", "reference_name": self.customer}
		).insert()
		doc.submit()
		self.assertEqual(("Added", None), (doc.entry_type, doc.reference_name))
		self.assertTrue(doc.journal_entry)

	def test_entries_and_their_journal_entries_cannot_be_cancelled(self):
		doc = frappe.get_doc(store_credit.ENTRY, self.give(5))
		self.assertRaises(frappe.LinkExistsError, frappe.get_doc("Journal Entry", doc.journal_entry).cancel)
		self.assertRaisesRegex(frappe.ValidationError, "opposite", doc.cancel)

	def test_credit_can_be_taken_back_for_a_cancelled_document(self):
		sale = self.sale(5, cash=5)
		reference = {"reference_doctype": sale.doctype, "reference_name": sale.name}
		self.give(5, **reference)
		sale.ignore_linked_doctypes = [store_credit.ENTRY]
		sale.flags.ignore_links = True
		sale.cancel()
		entry = frappe.get_doc(store_credit.ENTRY, self.give(-5, **reference))
		self.assertEqual((0, self.customer), (self.balance(), entry.customer_name))

	# At the till

	def test_sale_paid_with_credit_and_cash(self):
		self.give(30)
		sale = self.sale(50, credit=30, cash=20)
		self.assertEqual(0, self.balance())
		self.assertEqual("Paid", sale.status)
		entry = frappe.get_last_doc(store_credit.ENTRY, {"reference_name": sale.name})
		self.assertEqual(("Sale", -30, 0, None), (entry.entry_type, entry.amount, entry.balance_after, entry.journal_entry))

	def test_more_than_the_balance_is_refused(self):
		self.give(30)
		self.assertRaisesRegex(frappe.ValidationError, "less than", self.sale, 50, credit=31, cash=19)

	def test_balance_spent_elsewhere_after_the_draft_is_refused(self):
		self.give(30)
		draft = self.sale(30, credit=30, submit=False)
		self.sale(20, credit=20)
		self.assertRaisesRegex(frappe.ValidationError, "less than", draft.submit)

	def test_credit_is_never_paid_out_as_change(self):
		self.give(100)
		self.assertRaisesRegex(frappe.ValidationError, "more than the total", self.sale, 50, credit=60)
		self.sale(50, credit=40, cash=20)
		self.assertEqual(60, self.balance())

	def test_walk_in_sale_cannot_use_credit(self):
		self.assertRaisesRegex(frappe.ValidationError, "Choose the customer", self.sale, 5, credit=5, customer=self.walk_in)

	def test_cancelled_sale_gives_credit_back(self):
		self.give(30)
		sale = self.sale(30, credit=30)
		sale.cancel()
		self.assertEqual(30, self.balance())

	def test_return_goes_to_store_credit(self):
		refund = self.refund(self.sale(40, cash=40), 40)
		self.assertEqual(40, self.balance())
		refund.cancel()
		self.assertEqual(0, self.balance())

	def test_return_of_a_credit_sale_goes_back_to_credit(self):
		self.give(40)
		self.refund(self.sale(40, credit=40), None)
		self.assertEqual(40, self.balance())

	def test_refund_cannot_be_cancelled_once_spent(self):
		refund = self.refund(self.sale(40, cash=40), 40)
		self.sale(10, credit=10)
		self.assertRaisesRegex(frappe.ValidationError, "less than", refund.cancel)

	def test_walk_in_return_cannot_go_to_credit(self):
		sale = self.sale(40, cash=40, customer=self.walk_in)
		self.assertRaisesRegex(frappe.ValidationError, "no named customer", self.refund, sale, 40)

	def test_closing_the_till_moves_credit_only_once(self):
		from erpnext.accounts.doctype.pos_closing_entry.pos_closing_entry import make_closing_entry_from_opening

		before = self.liability()
		self.give(100)
		self.sale(70, credit=60, cash=10)
		self.refund(self.sale(25, cash=25), 25)
		self.assertEqual(65, self.balance())
		opening = frappe.get_last_doc("POS Opening Entry", {"pos_profile": self.profile, "status": "Open"})
		closing = make_closing_entry_from_opening(opening)
		closing.insert()
		closing.submit()
		self.assertEqual("Submitted", closing.status)
		self.assertEqual(65, self.balance())
		# Tests before this one left other sales on the same till, so check only this customer's.
		merged = frappe.get_all("Sales Invoice", filters={"customer": self.customer, "is_consolidated": 1}, pluck="name")
		self.assertTrue(merged)
		self.assertFalse(frappe.db.exists(store_credit.ENTRY, {"reference_name": ["in", merged]}))
		moved = frappe.get_all("GL Entry", filters={"account": self.setup["account"], "voucher_no": ["in", merged]}, fields=["debit", "credit"])
		self.assertEqual(-35, flt(sum(r.credit - r.debit for r in moved), 2))
		self.assertNotEqual(before, self.liability())
		frappe.get_doc(
			doctype="POS Opening Entry", company=COMPANY, pos_profile=self.profile, user=frappe.session.user, period_start_date=frappe.utils.now(), posting_date=today(),
			balance_details=[{"mode_of_payment": "Cash", "opening_amount": 0}],
		).insert().submit()

	def test_till_that_writes_sales_invoices(self):
		self.settings("Sales Invoice")
		before = self.liability()
		self.give(50)
		sale = self.sale(50, credit=50, doctype="Sales Invoice")
		self.assertEqual((0, 0), (self.balance(), flt(self.liability() - before, 2)))
		refund = self.refund(sale, 50)
		self.assertEqual((50, 50), (self.balance(), flt(self.liability() - before, 2)))
		refund.cancel()
		sale.reload()
		sale.cancel()
		self.assertEqual((50, 50), (self.balance(), flt(self.liability() - before, 2)))

	def test_payment_entry_cannot_use_store_credit(self):
		doc = frappe._dict(mode_of_payment="Store Credit")
		self.assertRaises(frappe.ValidationError, store_credit.validate_payment_entry, doc)

	def test_till_shows_the_balance(self):
		self.give(12.5)
		credit = store_credit.get_till_credit(self.customer, self.profile)
		self.assertEqual({"mode_of_payment": "Store Credit", "balance": 12.5, "walk_in": False}, credit)

	def test_other_users_cannot_read_a_balance(self):
		user = frappe.get_doc(
			doctype="User", email="store-credit-portal@example.com", first_name="Portal", user_type="Website User", send_welcome_email=0
		).insert()
		with self.set_user(user.name):
			self.assertRaises(frappe.PermissionError, store_credit.get_customer_credit, self.customer)
			self.assertRaises(frappe.PermissionError, store_credit.get_till_credit, self.customer, self.profile)
