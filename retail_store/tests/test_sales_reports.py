"""Offline tests for the sales report emails and product health checks ported from the old scripts."""

import datetime
import importlib
import sys
import types
import unittest
from unittest import mock


class Row(types.SimpleNamespace):
	def __init__(self, *args, **kwargs):
		if args:
			if len(args) != 1 or not isinstance(args[0], dict):
				raise TypeError("Row takes a mapping and/or keyword fields")
			kwargs = {**args[0], **kwargs}
		super().__init__(**kwargs)

	def get(self, key, default=None):
		return getattr(self, key, default)

	def __getitem__(self, key):
		return getattr(self, key)

	def __contains__(self, key):
		return hasattr(self, key)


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
		self.assertIn(
			"Cash is short by $5.00 (more than the $1.00 tolerance).",
			text,
		)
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

	def _invoice(self, **kw):
		base = dict(
			name="SINV-1",
			doctype="Sales Invoice",
			is_pos=1,
			posting_date="2026-12-30",
			posting_time="13:40:58.123456",
			base_net_total=56.0,
			base_grand_total=58.8,
			change_amount=0,
			set_warehouse=None,
			owner="ana@example.com",
			is_return=0,
			sold_by=None,
			item_warehouse="WH-W",
			warehouse="WH-W",
			backfilled=0,
		)
		base.update(kw)
		return base

	def _stub_sales_lookups(self, invoices, payments):
		sr = self.sr
		frappe = sys.modules["frappe"]

		def invoice_rows(doctype, from_date, to_date):
			return [row for row in invoices if row["doctype"] == doctype]

		def get_all(doctype, filters=None, fields=None, **kw):
			if doctype == "Store Outlets":
				return [Row(name="West", warehouse="WH-W", outlet_name="West")]
			if doctype == "Employee":
				return [Row(name="E1", user_id="ana@example.com", employee_name="Ana", preferred_name="Ana")]
			if doctype == "Sales Invoice Payment":
				parents = set((filters or {}).get("parent", [None, []])[1])
				parenttype = (filters or {}).get("parenttype")
				return [
					Row(parent=p["parent"], mode_of_payment=p["mode_of_payment"], amount=p["amount"])
					for p in payments
					if p["parent"] in parents and p["parenttype"] == parenttype
				]
			if doctype == "Mode of Payment":
				return [Row(name="Cash", type="Cash"), Row(name="Helcim Card", type="Bank")]
			return []

		frappe.get_all = get_all
		return mock.patch.object(sr, "_invoice_rows", side_effect=invoice_rows)

	def test_get_sales_accepts_plain_dict_invoice_rows(self):
		"""Regression: _invoice_rows used to return dicts, and find_store_warehouse read row.warehouse."""
		from retail_store.goals import find_store_warehouse

		plain = self._invoice()
		self.assertEqual(find_store_warehouse(plain, {"WH-W": "West"}), "WH-W")
		self.assertEqual(find_store_warehouse(Row(plain), {"WH-W": "West"}), "WH-W")
		self.assertEqual(find_store_warehouse(dict(plain, warehouse=None, item_warehouse="WH-W"), {"WH-W": "West"}), "WH-W")

		with self._stub_sales_lookups([plain], [{"parent": "SINV-1", "parenttype": "Sales Invoice", "mode_of_payment": "Cash", "amount": 56.0}]):
			sales = self.sr.get_sales("2026-12-30", "2026-12-30")
		self.assertEqual(len(sales), 1)
		self.assertEqual(sales[0].outlet, "West")
		self.assertTrue(sales[0].store)
		self.assertEqual(sales[0].net, 56.0)

	def test_cash_total_subtracts_change(self):
		invoice = self._invoice(base_net_total=15.5, base_grand_total=15.5, change_amount=4.5)
		payments = [{"parent": "SINV-1", "parenttype": "Sales Invoice", "mode_of_payment": "Cash", "amount": 20.0}]
		with self._stub_sales_lookups([invoice], payments):
			sales = self.sr.get_sales("2026-12-30", "2026-12-30")
		self.assertEqual(self.sr.cash_of(sales[0]), 15.5)
		self.assertEqual(self.sr.payments_by_kind(sales)["cash"], 15.5)

		now = datetime.datetime(2026, 12, 30, 19, 5)
		text = self.sr.build_eod_cash_section(now, sales, [], [], threshold=1)
		self.assertIn("West  $15.50", text)
		self.assertIn("Total      $15.50", text)

	def test_problem_sale_time_has_no_trailing_dot(self):
		self.assertEqual(self.sr.format_posting_time("9:40:58.123456"), "09:40:58")
		self.assertEqual(self.sr.format_posting_time("9:40:58."), "09:40:58")
		self.assertEqual(self.sr.format_posting_time(datetime.timedelta(hours=9, minutes=40, seconds=58)), "09:40:58")
		frappe = sys.modules["frappe"]
		frappe.get_all = lambda doctype, filters=None, fields=None, **kw: [
			Row(
				name="SINV-9",
				docstatus=2,
				posting_time="9:40:58.123456",
				grand_total=10,
				owner="ana",
				pos_profile="West 1",
				customer="Walk-in",
				status="Cancelled",
			)
		] if doctype in ("Sales Invoice", "POS Invoice") else []
		rows = self.sr.get_problem_sales(datetime.date(2026, 12, 30))
		self.assertTrue(rows)
		self.assertEqual(rows[0]["time"], "09:40:58")
		self.assertFalse(rows[0]["time"].endswith("."))

	def test_empty_health_checks_run_nothing(self):
		self.assertEqual(self.ph.find_issues([]), [])
		self.assertEqual(self.ph.find_issues(set()), [])
		off = Row(
			health_check_negative_stock=0,
			health_check_disabled_stock=0,
			health_check_missing_image=0,
			health_check_missing_price=0,
			health_check_brand_supplier=0,
			health_check_sku_format=0,
		)
		self.assertEqual(self.ph.enabled_checks(off), set())
		self.assertEqual(self.ph.find_issues(self.ph.enabled_checks(off)), [])

	def test_product_health_filter_uses_human_labels(self):
		from pathlib import Path

		js = Path(__file__).resolve().parents[1] / "retail_store" / "report" / "product_health" / "product_health.js"
		text = js.read_text()
		self.assertIn('label: __("No picture")', text)
		self.assertIn('label: __("SKU format (warning)")', text)
		self.assertNotIn('options: ["", "negative", "disabled", "image", "price", "brand", "sku"]', text)

	def test_eod_over_cash_wording(self):
		now = datetime.datetime(2026, 12, 30, 19, 5)
		week = [sale(stamp=datetime.datetime(2026, 12, 30, 12), payments=[pay("cash", 10)])]
		closures = [{"register": "West 1", "closed_at": datetime.datetime(2026, 12, 30, 19, 10), "counted": 129.85, "expected": 100}]
		text = self.sr.build_eod_cash_section(now, week, closures, [], threshold=1)
		self.assertIn("Cash is over by $29.85 (more than the $1.00 tolerance).", text)
		self.assertNotIn("over $1.00 difference", text)
