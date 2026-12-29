"""Offline tests: cash is the default payment method on every register."""

import importlib
import sys
import types
import unittest
from unittest import mock

TYPES = {"Cash": "Cash", "West Cash": "Cash", "Credit Card": "Bank", "Helcim Card": "Bank"}


class Profile(types.SimpleNamespace):
	def is_new(self):
		return self.new

	def append(self, field, values):
		row = types.SimpleNamespace(default=0, **values)
		self.payments.append(row)
		return row


class DefaultCashTest(unittest.TestCase):
	def setUp(self):
		f = types.ModuleType("frappe")
		f.db = mock.Mock()
		f.db.get_value.side_effect = lambda doctype, key, field=None: (
			TYPES.get(key) if doctype == "Mode of Payment" else {"West - C": "West"}.get(key["warehouse"])
		)
		f.db.exists.return_value = True
		f.get_all = lambda doctype, **kwargs: ["West"] if doctype == "Store Outlets" else ["West Cash", "Cash"]
		patcher = mock.patch.dict(sys.modules, {"frappe": f})
		patcher.start()
		self.addCleanup(patcher.stop)
		sys.modules.pop("retail_store.pos.default_cash", None)
		self.set_cash_default = importlib.import_module("retail_store.pos.default_cash").set_cash_default

	def default(self, modes, warehouse="Other - C", new=False):
		"""`modes` in order, the default one marked with a star."""
		rows = [types.SimpleNamespace(mode_of_payment=m.strip("*"), default=int("*" in m)) for m in modes]
		doc = Profile(payments=rows, warehouse=warehouse, company="C", new=new)
		self.set_cash_default(doc)
		return [row.mode_of_payment for row in doc.payments if row.default]

	def test_cash_replaces_a_card_as_the_default(self):
		self.assertEqual(self.default(["Credit Card*", "Helcim Card", "Cash"]), ["Cash"])

	def test_the_stores_own_cash_comes_first(self):
		self.assertEqual(self.default(["Cash*", "West Cash"], "West - C"), ["West Cash"])

	def test_new_register_without_cash_gets_it(self):
		self.assertEqual(self.default(["Credit Card*"], new=True), ["Cash"])
		self.assertEqual(self.default(["Credit Card*"], "West - C", new=True), ["West Cash"])

	def test_cash_that_was_taken_off_stays_off(self):
		self.assertEqual(self.default(["Credit Card*"]), ["Credit Card"])


if __name__ == "__main__":
	unittest.main()
