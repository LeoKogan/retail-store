"""Offline tests for the walk-in customer on registers."""

import importlib
import sys
import types
import unittest
from unittest import mock


class WalkInTest(unittest.TestCase):
	def setUp(self):
		f = types.ModuleType("frappe")
		f._ = lambda s: s
		f.bold = str
		f.ValidationError = type("ValidationError", (Exception,), {})

		def throw(message):
			raise f.ValidationError(message)

		f.throw = throw
		f.db = mock.Mock()
		f.db.exists.return_value = None
		f.get_all = mock.Mock(return_value=[])
		self.f = f
		credit = mock.Mock(is_walk_in_customer=lambda name: name == "Walk-in Customer")
		patcher = mock.patch.dict(sys.modules, {"frappe": f, "retail_store.store_credit": credit})
		patcher.start()
		self.addCleanup(patcher.stop)
		sys.modules.pop("retail_store.pos.walk_in", None)
		self.walk_in = importlib.import_module("retail_store.pos.walk_in")

	def invoice(self, customer="Walk-in Customer", **values):
		values = {"is_return": 0, "return_against": None, "redeem_loyalty_points": 0, **values}
		return types.SimpleNamespace(doctype="Sales Invoice", customer=customer, loyalty_program="5%", **values)

	def skipped(self, doc):
		self.walk_in.skip_loyalty_points(doc)
		return doc.loyalty_program is None

	def test_only_the_walk_in_customer_earns_nothing(self):
		self.assertTrue(self.skipped(self.invoice()))
		self.assertFalse(self.skipped(self.invoice("Ann")))

	def test_walk_in_customer_cannot_redeem(self):
		with self.assertRaises(self.f.ValidationError):
			self.skipped(self.invoice(redeem_loyalty_points=1))

	def test_return_takes_back_points_only_if_the_sale_earned_them(self):
		self.assertTrue(self.skipped(self.invoice(is_return=1, return_against="S1")))
		self.f.db.exists.return_value = "LPE1"
		self.assertFalse(self.skipped(self.invoice(is_return=1, return_against="S1")))

	def test_customer_that_registers_share_is_reused(self):
		self.f.db.get_value.side_effect = lambda doctype, name, *args, **kwargs: None
		self.f.get_all.return_value = ["Ann", "Counter", "Counter"]
		self.assertEqual(self.walk_in.find_walk_in_customer(), "Counter")
		self.f.get_all.return_value = ["Ann"]
		self.assertIsNone(self.walk_in.find_walk_in_customer())

	def test_chosen_customer_is_kept(self):
		doc = types.SimpleNamespace(customer="Ann")
		self.walk_in.set_default_customer(doc)
		self.assertEqual(doc.customer, "Ann")


if __name__ == "__main__":
	unittest.main()
