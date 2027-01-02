"""Offline tests of the shared menu: who sees which entry, and which pages show it."""

import importlib
import sys
import types
import unittest
from unittest import mock


class MenuTest(unittest.TestCase):
	def setUp(self):
		f = types.ModuleType("frappe")
		f._ = lambda s: s
		f.whitelist = lambda *a, **k: lambda fn: fn
		f.PermissionError = PermissionError
		f.session = types.SimpleNamespace(user="me@example.com")
		f.request = types.SimpleNamespace(path="/staff")
		f.db = mock.Mock()
		f.db.get_value.return_value = "System User"
		f.db.exists.return_value = None
		f.scrub = lambda s: s.lower().replace(" ", "_")
		f.get_hooks = mock.Mock(return_value=[])
		f.get_installed_apps = lambda: ["frappe", "retail_store"]
		f.has_permission = mock.Mock(return_value=True)
		f.get_doc = lambda *a: types.SimpleNamespace(is_permitted=lambda: True)
		self.f = f
		patcher = mock.patch.dict(sys.modules, {"frappe": f})
		patcher.start()
		self.addCleanup(patcher.stop)
		for module in ("retail_store.staff", "retail_store.menu"):
			sys.modules.pop(module, None)
			self.addCleanup(sys.modules.pop, module, None)
		self.menu = importlib.import_module("retail_store.menu")

	def roles(self, *roles):
		self.f.get_roles = lambda *a: [*roles, "All"]

	def titles(self):
		menu = self.menu.get_menu()
		return [item["title"] for section in menu["sections"] for item in section["items"]] if menu else None

	def test_associate_gets_no_manager_entries(self):
		self.roles("Sales Associate")
		titles = self.titles()
		self.assertIn("My Shifts", titles)
		self.assertIn("Inventory Counts", titles)
		self.assertIn("Expected deliveries", titles)
		sections = [section["title"] for section in self.menu.get_menu()["sections"]]
		self.assertEqual(sections[-2:], ["Receive Stock", "Store"])
		self.assertNotIn("Point of Sale", titles)
		self.assertNotIn("Employees", titles)
		self.assertNotIn("Labels", titles)  # Retail Labels isn't installed

	def test_manager_gets_the_lists_they_may_open(self):
		self.roles("Store Manager")
		self.f.has_permission = lambda doctype, right: doctype != "Leave Application"
		titles = self.titles()
		self.assertIn("Manage Shifts", titles)
		self.assertIn("Employees", titles)
		self.assertNotIn("Time Off Requests", titles)

	def test_receive_stock_is_below_catalog(self):
		self.roles("Store Manager")
		self.menu._can_open_till = lambda: True
		sections = [section["title"] for section in self.menu.get_menu()["sections"]]
		self.assertEqual(sections[sections.index("Catalog") + 1], "Receive Stock")

	def test_price_books_hidden_until_enabled(self):
		self.roles("Store Manager")
		self.assertNotIn("Price books", self.titles())
		from retail_store import catalog_features

		with mock.patch.object(catalog_features, "SHOW_PRICE_BOOKS", True):
			self.assertIn("Price books", self.titles())

	def test_website_login_gets_nothing_from_the_desk(self):
		self.roles("Store Manager")
		self.f.db.get_value.return_value = "Website User"
		self.assertFalse(self.menu.get_menu()["show_desk"])
		self.assertFalse({"Point of Sale", "Employees"} & set(self.titles()))

	def test_only_the_entries_of_other_apps_for_a_consignor(self):
		self.roles("Consignor")
		self.assertIsNone(self.menu.get_menu())
		self.f.get_hooks.return_value = ["app.entries"]
		self.f.get_attr = lambda path: lambda: [{"section": "Consignment", "title": "Home", "route": "/consignor/home"}]
		menu = self.menu.get_menu()
		self.assertEqual([s["title"] for s in menu["sections"]], ["Consignment"])
		self.assertFalse(menu["show_desk"])

	def test_marks_the_current_page_only(self):
		current = lambda path: self.menu._is_current({"route": "/consignor-products", "also": ["/consignor-products-edit"]}, path)
		self.assertTrue(current("consignor-products"))
		self.assertTrue(current("consignor-products-edit"))
		self.assertFalse(current("consignor-products-create"))

	def test_only_pages_that_ask_for_it(self):
		self.roles("Sales Associate")
		self.assertIsNone(self.menu.update_website_context({}))
		status = types.ModuleType("retail_store.pos.opening_status")
		status.menu_register_is_open = lambda: False
		with mock.patch.dict(sys.modules, {"retail_store.pos.opening_status": status}):
			values = self.menu.update_website_context({"website_sidebar": "Employee Side Bar"})
		self.assertEqual((values["show_sidebar"], values["no_cache"]), (1, 1))
		self.f.session.user = "Guest"
		values = self.menu.update_website_context({"retail_menu_page": True})
		self.assertEqual((values["show_sidebar"], values["no_cache"]), (0, 1))


	def test_sell_menu_shows_open_or_closed_register(self):
		self.roles("Sales Associate")
		status = types.ModuleType("retail_store.pos.opening_status")
		for opened, expected in ((True, "open"), (False, "closed")):
			status.menu_register_is_open = lambda opened=opened: opened
			with mock.patch.dict(sys.modules, {"retail_store.pos.opening_status": status}):
				menu = self.menu.update_website_context({"website_sidebar": "Employee Side Bar"})["retail_menu"]
			sell = next(i for sec in menu["sections"] for i in sec["items"] if i["title"] == "Sell")
			self.assertEqual(sell["register_status"], expected)

	def test_sell_menu_defaults_to_closed_on_lookup_error(self):
		self.roles("Sales Associate")
		status = types.ModuleType("retail_store.pos.opening_status")
		status.menu_register_is_open = mock.Mock(side_effect=RuntimeError("lookup failed"))
		self.f.log_error = mock.Mock()
		self.f.get_traceback = lambda: "traceback"
		with mock.patch.dict(sys.modules, {"retail_store.pos.opening_status": status}):
			menu = self.menu.update_website_context({"website_sidebar": "Employee Side Bar"})["retail_menu"]
		sell = next(i for sec in menu["sections"] for i in sec["items"] if i["title"] == "Sell")
		self.assertEqual(sell["register_status"], "closed")
		self.f.log_error.assert_called_once()

if __name__ == "__main__":
	unittest.main()
