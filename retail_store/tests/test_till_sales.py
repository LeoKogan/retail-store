"""Offline tests: store and employee sales are added up from till invoices."""

import importlib
import sys
import types
import unittest
from unittest import mock


class TillSalesTest(unittest.TestCase):
	def setUp(self):
		utils = types.ModuleType("frappe.utils")
		utils.flt = lambda v, precision=None: round(float(v or 0), precision if precision is not None else 9)
		utils.add_days = utils.getdate = utils.today = mock.Mock()
		frappe = types.ModuleType("frappe")
		patcher = mock.patch.dict(sys.modules, {"frappe": frappe, "frappe.utils": utils})
		patcher.start()
		self.addCleanup(patcher.stop)
		sys.modules.pop("retail_store.sales", None)
		self.addCleanup(sys.modules.pop, "retail_store.sales", None)
		self.sales = importlib.import_module("retail_store.sales")

	def add_up(self, *rows):
		base = dict(docstatus=1, posting_date="D1", set_warehouse=None, owner="ana", sold_by=None, warehouse="WH-W")
		return self.sales.add_up_sales(
			[types.SimpleNamespace(**{**base, **row}) for row in rows],
			{"WH-W": "West", "WH-S": "South"},
			{"ana": "EMP-A", "ben": "EMP-B"},
		)

	def test_a_return_counts_against_the_original_seller(self):
		outlets, employees = self.add_up(
			dict(base_net_total=100.1),
			dict(base_net_total=50.2, owner="ben"),
			dict(base_net_total=-30, owner="ben", sold_by="ana", posting_date="D2"),
		)
		self.assertEqual(outlets, {("D1", "West"): 150.3, ("D2", "West"): -30})
		self.assertEqual(
			employees, {("D1", "EMP-A"): 100.1, ("D1", "EMP-B"): 50.2, ("D2", "EMP-A"): -30}
		)

	def test_a_cancelled_sale_brings_the_day_to_zero(self):
		outlets, employees = self.add_up(dict(base_net_total=80, docstatus=2))
		self.assertEqual(outlets, {("D1", "West"): 0})
		self.assertEqual(employees, {("D1", "EMP-A"): 0})

	def test_store_and_seller_must_be_known(self):
		outlets, employees = self.add_up(
			dict(base_net_total=10, warehouse="Other", set_warehouse="WH-S", owner="nobody"),
			dict(base_net_total=10, warehouse=None),
		)
		self.assertEqual(outlets, {("D1", "South"): 10})
		self.assertEqual(employees, {("D1", "EMP-A"): 10})


if __name__ == "__main__":
	unittest.main()
