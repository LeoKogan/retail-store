"""Offline tests for the sales report emails and product health checks ported from the old scripts."""

import datetime
import importlib
import sys
import types
import unittest
from unittest import mock


class Row(types.SimpleNamespace):
	def get(self, key, default=None):
		return getattr(self, key, default)


def sale(**kw):
	base = dict(store=True, outlet="West", outlet_label="West", employee="E1", employee_label="Ana", net=0, payments=[])
	base.update(kw)
	base.setdefault("date", base["stamp"].date())
	return Row(**base)


def pay(kind, amount):
	return Row(kind=kind, amount=amount, mode=kind)


class SalesReportsTest(unittest.TestCase):
	def setUp(self):
		utils = types.ModuleType("frappe.utils")
		utils.add_days = utils.today = mock.Mock()
		utils.getdate = datetime.date.fromisoformat
		utils.flt = lambda v, precision=None: round(float(v or 0), precision if precision is not None else 9)
		utils.cint = lambda v: int(float(v or 0))
		utils.get_datetime = lambda v: v if isinstance(v, datetime.datetime) else datetime.datetime.fromisoformat(str(v))
		utils.get_system_timezone = lambda: "America/Edmonton"
		frappe = types.ModuleType("frappe")
		frappe._ = lambda text: text
		frappe._dict = Row
		frappe.whitelist = lambda *a, **k: (lambda f: f)
		patcher = mock.patch.dict(sys.modules, {"frappe": frappe, "frappe.utils": utils})
		patcher.start()
		self.addCleanup(patcher.stop)
		for module in ("retail_store.backfill", "retail_store.goals", "retail_store.sales_reports", "retail_store.product_health"):
			sys.modules.pop(module, None)
			self.addCleanup(sys.modules.pop, module, None)
		self.sr = importlib.import_module("retail_store.sales_reports")
		self.ph = importlib.import_module("retail_store.product_health")

	def test_hours_and_recipients(self):
		sr = self.sr
		self.assertEqual(sr.parse_hours("10-12, 15"), [10, 11, 12, 15])
		self.assertEqual(sr.parse_hours("bad, 30"), [])
		self.assertEqual(sr.parse_recipients("a@example.com, b@example.com\na@example.com; nope"), ["a@example.com", "b@example.com"])
		wed = datetime.datetime(2026, 12, 30, 19)
		sun = datetime.datetime(2026, 12, 27, 17)
		self.assertTrue(sr.is_last_hourly_of_day(wed, "10-19", "10-17"))
		self.assertFalse(sr.is_last_hourly_of_day(wed.replace(hour=17), "10-19", "10-17"))
		self.assertTrue(sr.is_last_hourly_of_day(sun, "10-19", "10-17"))
		self.assertFalse(sr.is_last_hourly_of_day(sun.replace(hour=19), "10-19", "10-17"))

	def test_market_week(self):
		sr = self.sr
		wed, sun, start, end, complete = sr.market_week_bounds(datetime.datetime(2026, 12, 28, 12), False)  # Monday
		self.assertEqual((wed, sun, complete), (datetime.date(2026, 12, 23), datetime.date(2026, 12, 27), True))
		wed, sun, start, end, complete = sr.market_week_bounds(datetime.datetime(2026, 12, 27, 17), True)  # Sunday end
		self.assertEqual((wed, complete), (datetime.date(2026, 12, 23), True))
		self.assertEqual(end, datetime.datetime(2026, 12, 28))
		_, _, _, end, complete = sr.market_week_bounds(datetime.datetime(2026, 12, 31, 19), True)  # Thursday
		self.assertFalse(complete)

	def test_hourly_report(self):
		now = datetime.datetime(2026, 12, 30, 14, 5)
		sales = [
			sale(stamp=datetime.datetime(2026, 12, 30, 13, 30), net=100, payments=[pay("cash", 40), pay("card", 60)]),
			sale(stamp=datetime.datetime(2026, 12, 30, 10, 0), net=50, payments=[pay("gift", 50)]),
			sale(stamp=datetime.datetime(2026, 12, 30, 13, 45), net=20, store=False, outlet=None),
		]
		body, has = self.sr.build_hourly_report(now, sales, {"West": 200})
		self.assertTrue(has)
		self.assertIn("Hour $100.00", body)
		self.assertIn("Day $150.00", body)
		self.assertIn("to go $50.00", body)
		self.assertIn("Cash: $40.00", body)
		self.assertIn("Gift Card: $50.00", body)
		self.assertIn("Online and other sales: $20.00", body)
		body, _ = self.sr.build_hourly_report(now, sales, {"West": 120})
		self.assertIn("Over", body)

	def test_eod_cash(self):
		now = datetime.datetime(2026, 12, 27, 17, 5)  # Sunday, end of day
		week = [
			sale(stamp=datetime.datetime(2026, 12, 24, 12), payments=[pay("cash", 30)]),  # Thursday
			sale(stamp=datetime.datetime(2026, 12, 25, 12), payments=[pay("cash", 10)]),  # Friday
			sale(stamp=datetime.datetime(2026, 12, 26, 12), payments=[pay("cash", 20), pay("card", 99)]),
		]
		closures = [{"register": "West 1", "closed_at": datetime.datetime(2026, 12, 27, 17, 10), "counted": 95, "expected": 100}]
		text = self.sr.build_eod_cash_section(now, week, closures, [{"register": "South 1"}], threshold=1)
		self.assertNotIn("CFM", text)
		self.assertIn("West  $60.00", text)
		self.assertIn("Monday deposit", text)
		self.assertIn("Fri $10.00 + Sat $20.00", text)
		self.assertIn("counted $95.00 vs expected $100.00, short $5.00 (over $1.00 difference)", text)
		self.assertIn("South 1: still open", text)

	def test_payment_kind(self):
		k = self.sr.payment_kind
		self.assertEqual(k("Cash", "Cash"), "cash")
		self.assertEqual(k("Cash Rounding", "Cash"), "other")
		self.assertEqual(k("Gift Card", "Cash"), "gift")
		self.assertEqual(k("Helcim Card", "Bank"), "card")
		self.assertEqual(k("Store Credit", "General"), "store_credit")

	def test_nightly_report(self):
		day = datetime.date(2026, 12, 30)
		sales = [
			sale(stamp=datetime.datetime(2026, 12, 30, 12), net=80, payments=[pay("cash", 80)]),
			sale(stamp=datetime.datetime(2026, 12, 2, 12), net=20, employee="E2", employee_label="Ben"),
		]
		rows = [
			{"name": "Ana", "sales": 80, "hours": 4},
			{"name": "Ben", "sales": 20, "hours": 0},
		]
		body = self.sr.build_nightly_report(day, sales, rows, consignor_share=50)
		self.assertIn("Sales:\t$80.00", body)
		self.assertIn("Cash:\t$80.00", body)
		self.assertIn("Sales:\t$100.00", body)
		self.assertIn("Consignors' share: $50.00 | 50.00%", body)
		self.assertIn("20.00", body)

	def test_sku_format(self):
		p = self.ph.sku_problem
		self.assertIsNone(p("ALI-JJD-0001"))
		self.assertIsNone(p("ALI-SUP123"))
		self.assertIsNotNone(p("ALI-jjd-001"))
		self.assertIsNotNone(p("ALIJJD0001"))
		self.assertIsNotNone(p("A-JJD-0001"))
