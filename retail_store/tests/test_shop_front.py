"""Offline tests of the shop front: which pages get the design, and how hours read."""

import datetime
import importlib
import sys
import types
import unittest
from html import escape
from unittest import mock


def row(day, start="9:00", end="17:00", state="Open"):
	return types.SimpleNamespace(dayoftheweek=day, open_or_close=state, open_time=start, close_time=end)


class ShopFrontTest(unittest.TestCase):
	def setUp(self):
		f = types.ModuleType("frappe")
		u = types.ModuleType("frappe.utils")
		u.cint = lambda v: int(v or 0)
		u.get_time = lambda v: datetime.datetime.strptime(v, "%H:%M").time()
		u.escape_html = escape
		f.utils = u
		self.values = {"enabled": 1, "announcement": "Free <b>delivery</b>"}
		f.db = mock.Mock()
		f.db.get_single_value = lambda doctype, field: self.values.get(field)
		f.get_installed_apps = lambda: ["frappe", "retail_store"]
		patcher = mock.patch.dict(sys.modules, {"frappe": f, "frappe.utils": u})
		patcher.start()
		self.addCleanup(patcher.stop)
		sys.modules.pop("retail_store.shop_front", None)
		self.addCleanup(sys.modules.pop, "retail_store.shop_front", None)
		self.front = importlib.import_module("retail_store.shop_front")

	def test_public_page_gets_the_design_and_an_escaped_bar(self):
		values = self.front.update_website_context({"body_class": "product-page", "banner_html": "<i>old</i>"})
		self.assertEqual(values["body_class"], "product-page rs-shop")
		self.assertIn("Free &lt;b&gt;delivery", values["banner_html"])
		self.assertTrue(values["banner_html"].endswith("<i>old</i>"))

	def test_staff_and_portal_pages_are_left_alone(self):
		for context in ({"retail_menu_page": True}, {"website_sidebar": "Employee Side Bar"}, {"show_sidebar": 1}):
			self.assertIsNone(self.front.update_website_context(context))

	def test_off_changes_nothing(self):
		self.values["enabled"] = 0
		self.assertIsNone(self.front.update_website_context({}))

	def test_days_with_the_same_hours_are_joined(self):
		rows = [row("Monday", state="Closed"), row("Wednesday"), row("Thursday"), row("Sunday"), row("Friday", end="18:30")]
		self.assertEqual(
			self.front.group_hours(rows),
			[
				("Monday", "Closed"),
				("Wednesday to Thursday", "9am to 5pm"),
				("Friday", "9am to 6:30pm"),
				("Sunday", "9am to 5pm"),
			],
		)

	def test_no_products_without_the_webshop_app(self):
		self.assertEqual(self.front.get_new_arrivals(8), [])


if __name__ == "__main__":
	unittest.main()
