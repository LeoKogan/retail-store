"""Offline tests: sales are added up from till invoices, and goals per weekday and month."""

import datetime
import importlib
import sys
import types
import unittest
from unittest import mock


class TillSalesTest(unittest.TestCase):
	def setUp(self):
		utils = types.ModuleType("frappe.utils")
		utils.flt = lambda v, precision=None: round(float(v or 0), precision if precision is not None else 9)
		utils.add_days = utils.today = mock.Mock()
		utils.getdate = datetime.date.fromisoformat
		frappe = types.ModuleType("frappe")
		frappe._ = lambda text: text
		frappe.throw = mock.Mock(side_effect=ValueError)
		patcher = mock.patch.dict(sys.modules, {"frappe": frappe, "frappe.utils": utils})
		patcher.start()
		self.addCleanup(patcher.stop)
		for module in ("retail_store.backfill", "retail_store.goals", "retail_store.sales"):
			sys.modules.pop(module, None)
			self.addCleanup(sys.modules.pop, module, None)
		self.goals = importlib.import_module("retail_store.goals")
		self.sales = importlib.import_module("retail_store.sales")

	def add_up(self, *rows):
		base = dict(docstatus=1, posting_date="D1", set_warehouse=None, owner="ana", sold_by=None, warehouse="WH-W", item_warehouse=None)

		class Row(types.SimpleNamespace):
			def get(self, key):
				return getattr(self, key, None)

		return self.sales.add_up_sales(
			[Row(**{**base, **row}) for row in rows],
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

	def test_past_sales_count_for_the_store_only(self):
		outlets, employees = self.add_up(
			dict(base_net_total=100, backfilled=1),
			dict(base_net_total=-40, owner="ben", sold_by="ana", backfilled=0, original_backfilled=1),
		)
		self.assertEqual(outlets, {("D1", "West"): 60})
		self.assertEqual(employees, {})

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

	def outlet(self, *goals):
		class Row(types.SimpleNamespace):
			def get(self, key):
				return getattr(self, key, None)

		class Outlet(Row):
			def append(self, field, values):
				getattr(self, field).append(Row(**values))

		hours = [
			Row(dayoftheweek="Monday", open_or_close="Open", target_sales=900),
			Row(dayoftheweek="Tuesday", open_or_close="Closed", target_sales=500),
		]
		return Outlet(lights_on_goals=[Row(**g) for g in goals], outlet_hours_and_target_sales=hours)

	def test_goal_depends_on_weekday_and_month(self):
		outlet = self.outlet(dict(month="July", monday=1500))
		self.goals.prepare_lights_on_goals(outlet)
		self.assertEqual([row.month for row in outlet.lights_on_goals], list(self.goals.MONTHS))
		goal = lambda date: self.goals.get_lights_on_goal(outlet, date)
		self.assertEqual(goal("2026-07-06"), 1500)  # Monday in July, typed in
		self.assertEqual(goal("2026-12-28"), 900)  # Monday, from the older amount per weekday
		self.assertEqual(goal("2026-12-29"), 0)  # closed on Tuesdays

	def test_a_month_can_be_there_only_once(self):
		with self.assertRaises(ValueError):
			self.goals.prepare_lights_on_goals(self.outlet(dict(month="May"), dict(month="May")))

	def test_a_past_sale_belongs_to_the_store_on_its_rows(self):
		"""Not to the register of whoever ran the import, and never to online and other sales."""
		past = dict(base_net_total=60, backfilled=1, item_warehouse="WH-S")
		for register in ("WH-W", None):
			outlets, employees = self.add_up(dict(past, warehouse=register))
			self.assertEqual((outlets, employees), ({("D1", "South"): 60}, {}))

	def test_an_online_order_from_a_store_counts_for_that_store(self):
		row = lambda amount, warehouse, docstatus=1: types.SimpleNamespace(
			docstatus=docstatus, posting_date="D1", warehouse=warehouse, base_net_amount=amount
		)
		self.assertEqual(
			self.sales.add_invoiced_sales(
				{("D1", "West"): 100},
				[row(30, "WH-W"), row(-5, "WH-W"), row(40, "WH-S", 2), row(900, "Online")],
				{"WH-W": "West", "WH-S": "South"},
			),
			{("D1", "West"): 125, ("D1", "South"): 0},
		)

	def test_other_sales_are_what_no_store_sold(self):
		class Row(types.SimpleNamespace):
			def get(self, key):
				return getattr(self, key, None)

		def invoice(amount, **kw):
			base = dict(is_pos=0, is_consolidated=0, set_warehouse=None, warehouse=None, item_warehouse=None, base_net_amount=amount)
			return Row(**{**base, **kw})

		self.assertEqual(
			self.goals.add_up_other_sales(
				[
					invoice(500, is_pos=1, warehouse="WH-W"),  # a store's till
					invoice(70, is_pos=1, set_warehouse="WH-S"),
					invoice(60, is_pos=1, backfilled=1, item_warehouse="WH-S"),  # a past store sale
					invoice(1000, item_warehouse="Online"),
					invoice(-100),  # an online return
					invoice(30, item_warehouse="WH-W"),  # invoiced from a store's warehouse
				],
				{"WH-W", "WH-S"},
			),
			900,
		)


if __name__ == "__main__":
	unittest.main()
