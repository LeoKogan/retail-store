"""Customer display controller must be importable and run for /register-display.

Frappe loads a www page controller as page_name.replace("-", "_") + ".py".
A file named register-display.py is never imported, so guests are not
redirected and {{ csrf_token }} is left unrendered.
"""

import importlib
import os
import sys
import types
import unittest
from unittest import mock

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WWW = os.path.join(APP, "www")


class RegisterDisplayControllerTest(unittest.TestCase):
	def setUp(self):
		self.frappe = types.ModuleType("frappe")
		self.frappe._ = lambda message: message
		self.frappe.Redirect = type("Redirect", (Exception,), {})
		self.frappe.PermissionError = type("PermissionError", (Exception,), {})
		self.frappe.session = types.SimpleNamespace(user="Guest")
		self.frappe.local = types.SimpleNamespace(flags=types.SimpleNamespace())
		self.frappe.sessions = types.SimpleNamespace(get_csrf_token=lambda: "csrf-live")
		self.frappe.get_roles = lambda: ["System Manager"]
		self.frappe.has_permission = lambda *args, **kwargs: True
		access = types.ModuleType("retail_store.pos.access")
		access.require_till = lambda: None
		self.patcher = mock.patch.dict(
			sys.modules,
			{"frappe": self.frappe, "retail_store.pos.access": access},
		)
		self.patcher.start()
		sys.modules.pop("retail_store.www.register_display", None)

	def tearDown(self):
		sys.modules.pop("retail_store.www.register_display", None)
		self.patcher.stop()

	def test_template_route_loads_the_underscore_controller(self):
		template = "register-display.html"
		page_name = os.path.splitext(template)[0]
		controller = page_name.replace("-", "_") + ".py"
		self.assertEqual(controller, "register_display.py")
		self.assertTrue(os.path.isfile(os.path.join(WWW, template)))
		self.assertTrue(os.path.isfile(os.path.join(WWW, controller)))
		self.assertFalse(os.path.isfile(os.path.join(WWW, "register-display.py")))

	def test_controller_imports_and_redirects_guests(self):
		controller = importlib.import_module("retail_store.www.register_display")
		self.assertTrue(callable(controller.get_context))
		context = types.SimpleNamespace()
		with self.assertRaises(self.frappe.Redirect):
			controller.get_context(context)
		self.assertEqual(
			self.frappe.local.flags.redirect_location,
			"/login?redirect-to=/register-display",
		)

	def test_signed_in_controller_sets_csrf_token(self):
		self.frappe.session.user = "Administrator"
		controller = importlib.import_module("retail_store.www.register_display")
		context = types.SimpleNamespace()
		controller.get_context(context)
		self.assertEqual(context.csrf_token, "csrf-live")
		self.assertEqual(context.title, "Customer display")
		with open(os.path.join(WWW, "register-display.html"), encoding="utf-8") as handle:
			html = handle.read()
		self.assertIn('data-csrf="{{ csrf_token }}"', html)
