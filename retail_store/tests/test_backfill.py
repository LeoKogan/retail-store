"""Past sales from another system: bench --site <site> run-tests --module retail_store.tests.test_backfill"""

import unittest

try:
	import frappe
except ImportError as error:
	raise unittest.SkipTest("needs a bench") from error

from frappe.utils import add_days, today

from retail_store.sales import get_till_invoices
from retail_store.tests import test_store_credit as base


class TestBackfill(base.TestStoreCredit):
	"""Uses the company, till and customers of the store credit tests."""

	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		cls.program = frappe.get_doc(
			doctype="Loyalty Program",
			loyalty_program_name="Backfill Test Program",
			loyalty_program_type="Single Tier Program",
			from_date=add_days(today(), -30),
			company=base.COMPANY,
			conversion_factor=0.01,
			expense_account=frappe.db.get_value("Account", {"company": base.COMPANY, "root_type": "Expense", "is_group": 0}),
			cost_center=frappe.db.get_value("Company", base.COMPANY, "cost_center"),
			collection_rules=[{"tier_name": "Everyone", "collection_factor": 0.2, "min_spent": 0}],
		).insert().name

	def setUp(self):
		super().setUp()
		self.settings("Sales Invoice")
		frappe.db.set_value("Customer", self.customer, "loyalty_program", self.program)

	def past_sale(self, total=100, cash=100, credit=0, external_id=None, **values):
		return self.sale(
			total, cash=cash, credit=credit, doctype="Sales Invoice", is_backfilled_sale=1,
			external_id=external_id or frappe.generate_hash(length=20),
			set_posting_time=1, posting_date=add_days(today(), -10), is_created_using_pos=0, **values,
		)

	def points(self):
		return sum(frappe.get_all("Loyalty Point Entry", filters={"customer": self.customer}, pluck="loyalty_points"))

	def test_new_sale_still_earns_points(self):
		self.sale(100, cash=100, doctype="Sales Invoice")
		self.assertEqual(500, self.points())

	def test_past_sale_earns_no_points_even_when_returned_or_cancelled(self):
		sale = self.past_sale()
		self.assertEqual(add_days(today(), -10), str(sale.posting_date))
		self.assertEqual(0, self.points())
		back = self.refund(sale, 0)
		self.assertFalse(back.is_backfilled_sale or back.external_id)
		self.assertEqual(0, self.points())
		back.cancel()
		self.assertEqual(0, self.points())
		sale.reload()
		sale.cancel()
		self.assertEqual(0, self.points())

	def test_past_sale_without_a_till_payment(self):
		sale = self.past_sale(cash=0, is_pos=0, pos_profile=None)
		self.assertEqual((1, 0), (sale.docstatus, self.points()))

	def test_past_sale_leaves_store_credit_alone(self):
		self.give(30)
		sale = self.past_sale(cash=0, credit=100)  # more than today's balance
		self.assertEqual(30, self.balance())
		sale.cancel()
		self.assertEqual(30, self.balance())

	def test_past_return_leaves_balances_alone(self):
		sale = self.past_sale()
		back = frappe.get_module("erpnext.accounts.doctype.sales_invoice.sales_invoice").make_sales_return(sale.name)
		back.update({"is_backfilled_sale": 1, "external_id": frappe.generate_hash(length=20)})
		back.set("payments", [])
		back.append("payments", {"mode_of_payment": "Store Credit", "amount": -100})
		back.insert()
		back.submit()
		self.assertEqual((0, 0), (self.balance(), self.points()))

	def test_new_return_of_a_past_sale_can_go_to_store_credit(self):
		self.refund(self.past_sale(), 100)
		self.assertEqual(100, self.balance())

	def test_hourly_sales_know_past_sales_and_their_returns(self):
		sale = self.past_sale()
		self.refund(sale, 0)
		self.sale(20, cash=20, doctype="Sales Invoice")
		rows = [r for r in get_till_invoices(add_days(today(), -11)) if r.base_net_total in (100, -100, 20)]
		self.assertEqual(
			[(-100, 0, 1), (20, 0, 0), (100, 1, 0)],
			sorted((r.base_net_total, r.backfilled or 0, r.original_backfilled or 0) for r in rows),
		)

	def test_points_cannot_be_redeemed(self):
		sale = self.past_sale(submit=False)
		sale.redeem_loyalty_points = 1
		self.assertRaisesRegex(frappe.ValidationError, "redeem", sale.save)

	def test_same_sale_is_refused_twice_but_not_after_cancelling(self):
		sale = self.past_sale(external_id=" SALE-1 ")
		self.assertEqual("SALE-1", sale.external_id)
		self.assertRaises(frappe.DuplicateEntryError, self.past_sale, external_id="SALE-1")
		sale.cancel()
		self.past_sale(external_id="SALE-1")

	def test_staff_cannot_mark_a_sale(self):
		sale = self.sale(20, cash=20, doctype="Sales Invoice", submit=False)
		roles = frappe.get_roles
		frappe.get_roles = lambda *a, **k: ["Sales Associate"]
		try:
			sale.save()
			sale.is_backfilled_sale = 1
			self.assertRaises(frappe.PermissionError, sale.save)
		finally:
			frappe.get_roles = roles


# Only the tests above, not the inherited ones again.
for name in dir(base.TestStoreCredit):
	if name.startswith("test_"):
		setattr(TestBackfill, name, None)


def load_tests(loader, tests, pattern):
	return loader.loadTestsFromTestCase(TestBackfill)
