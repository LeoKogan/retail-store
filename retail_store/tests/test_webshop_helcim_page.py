"""The shop with the Helcim app before and after it got one settings page. Offline."""

import importlib
import sys
import types
import unittest
from unittest import mock

from retail_store.tests.test_webshop_qa import _frappe_stub

OLD, NEW = "Helcim Online Settings", "Helcim Settings"


class WebshopHelcimPageTest(unittest.TestCase):
	def setUp(self):
		self.f, utils = _frappe_stub()
		self.ready = mock.Mock(return_value=True)
		online = types.ModuleType("helcim_integration.api.online")
		online.is_ready = self.ready
		modules = {
			"frappe": self.f,
			"frappe.utils": utils,
			"helcim_integration": types.ModuleType("helcim_integration"),
			"helcim_integration.api": types.ModuleType("helcim_integration.api"),
			"helcim_integration.api.online": online,
		}
		patcher = mock.patch.dict(sys.modules, modules)
		patcher.start()
		self.addCleanup(patcher.stop)
		for name in list(sys.modules):
			if name.startswith("retail_store.webshop"):
				sys.modules.pop(name)
		self.doctypes = {NEW}
		self.f.db.exists = lambda doctype, name=None: name in self.doctypes

	def module(self, name):
		return importlib.import_module(f"retail_store.webshop.{name}")

	def test_new_helcim_app_says_whether_it_is_ready(self):
		ready = self.module("checkout")._gateway_ready
		self.assertTrue(ready("Helcim"))
		self.ready.return_value = False
		self.assertFalse(ready("Helcim"))
		self.doctypes = set()
		self.assertFalse(ready("Helcim"))

	def test_old_helcim_app_still_works(self):
		self.doctypes = {OLD, NEW}
		page = types.SimpleNamespace(enabled=1, get_password=lambda *a, **k: "token")
		self.f.get_single = mock.Mock(return_value=page)
		self.assertTrue(self.module("checkout")._gateway_ready("Helcim"))
		self.f.get_single.assert_called_with(OLD)
		self.ready.assert_not_called()
		self.assertEqual(self.module("setup")._helcim_settings_doctype(), OLD)

	def test_setup_turns_the_shop_on_once_and_leaves_a_switch_that_is_off(self):
		setup = self.module("setup")
		for stored, writes in (({}, 1), ({"online_enabled": "0"}, 0), ({"online_enabled": "1"}, 0)):
			self.f.db.get_singles_dict = mock.Mock(return_value=stored)
			self.f.db.set_single_value = mock.Mock()
			setup._enable_helcim_online()
			self.assertEqual(self.f.db.set_single_value.call_count, writes, stored)


if __name__ == "__main__":
	unittest.main()
