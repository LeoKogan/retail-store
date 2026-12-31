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

		class Doc(dict):
			__getattr__ = dict.get

		f._dict = Doc
		f.session = types.SimpleNamespace(user="Guest")
		f.get_cached_doc = lambda doctype, name=None: Doc(self.values)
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

	def test_fonts_and_colours_come_from_the_settings(self):
		self.values.update(
			bar_color="#112233", heading_font="My Font", heading_font_file="/files/my.woff2", corners="Rounded"
		)
		values = self.front.update_website_context({})
		self.assertEqual(values["body_class"], "rs-shop rs-shop-rounded")
		style = values["banner_html"]
		self.assertIn("--rs-shop-bar:#112233;--rs-shop-on-bar:#ffffff;", style)
		self.assertIn('@font-face{font-family:"My Font";src:url("/files/my.woff2")', style)
		self.assertIn('--rs-shop-heading-font:"My Font", var(--font-stack);', style)

	def test_without_settings_the_theme_is_used(self):
		style = self.front.update_website_context({})["banner_html"]
		self.assertIn("<style>body.rs-shop{}</style>", style)

	def test_text_stays_readable_on_any_colour(self):
		self.assertEqual(self.front.readable_on("#fff"), "#000000")
		self.assertEqual(self.front.readable_on("#000080"), "#ffffff")
		self.assertIsNone(self.front.readable_on(None))

	def test_a_visitor_sees_the_shop_price_without_a_customer_being_made(self):
		product = types.ModuleType("erpnext.utilities.product")
		product.get_price = mock.Mock(return_value={"formatted_price": "$ 5.00"})
		modules = {
			"erpnext": types.ModuleType("erpnext"),
			"erpnext.utilities": types.ModuleType("erpnext.utilities"),
			"erpnext.utilities.product": product,
		}
		self.values.update(show_price=1, price_list="Retail", default_customer_group="All", company="Co")
		with mock.patch.dict(sys.modules, modules):
			self.assertEqual(self.front.get_shop_price("A")["formatted_price"], "$ 5.00")
			self.values["hide_price_for_guest"] = 1
			self.assertIsNone(self.front.get_shop_price("A"))
			self.values.update(hide_price_for_guest=0, show_price=0)
			self.assertIsNone(self.front.get_shop_price("A"))
		product.get_price.assert_called_once_with("A", "Retail", "All", "Co")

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
