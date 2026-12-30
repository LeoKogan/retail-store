"""Offline tests: closing the register, and loyalty customers on the POS."""

import importlib
import json
import os
import sys
import types
import unittest
from unittest import mock

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class ClosingAlertTest(unittest.TestCase):
	"""An error in this condition stops the register from closing."""

	def setUp(self):
		with open(os.path.join(APP, "fixtures", "notification.json")) as f:
			rows = {row["name"]: row for row in json.load(f)}
		self.condition = rows["Discrepancy on Register Closure"]["condition"]

	def alerts(self, count_type, difference):
		doc = types.SimpleNamespace(count_type=count_type, difference=difference)
		# Frappe's safe_eval has no abs() or other built-in functions either.
		return bool(eval(self.condition, {"__builtins__": {}}, {"doc": doc}))

	def test_alerts_above_one_dollar(self):
		for difference in (-53.2, -1.01, 1.01, 20):
			self.assertTrue(self.alerts("Closing", difference), difference)

	def test_no_alert_for_small_differences_or_opening(self):
		for difference in (None, 0, 1, -1, -0.02):
			self.assertFalse(self.alerts("Closing", difference), difference)
		self.assertFalse(self.alerts("Opening", -53.2))


class LoyaltyProgramTest(unittest.TestCase):
	def test_saved_only_when_it_changes(self):
		f = types.ModuleType("frappe")
		f.whitelist = lambda *a, **k: lambda fn: fn
		f.db = mock.Mock()
		f.db.get_value.return_value = "Rewards"
		utils = types.ModuleType("frappe.utils")
		utils.flt = float
		invoice = types.ModuleType("erpnext.accounts.doctype.sales_invoice.sales_invoice")
		invoice.set_loyalty_program = mock.Mock()
		modules = {"frappe": f, "frappe.utils": utils, invoice.__name__: invoice}
		parts = invoice.__name__.split(".")
		for end in range(1, len(parts)):
			name = ".".join(parts[:end])
			modules[name] = types.ModuleType(name)
		with mock.patch.dict(sys.modules, modules):
			sys.modules.pop("retail_store.loyalty", None)
			loyalty = importlib.import_module("retail_store.loyalty")
			loyalty.set_loyalty_program("Any Customer", "Rewards")
			invoice.set_loyalty_program.assert_not_called()
			loyalty.set_loyalty_program("Any Customer", "Other")
			invoice.set_loyalty_program.assert_called_once_with("Any Customer", "Other")
		sys.modules.pop("retail_store.loyalty", None)


if __name__ == "__main__":
	unittest.main()
