"""Offline tests: customer matching and the role-limit switch for promotions."""

import importlib
import sys
import types
import unittest
from unittest import mock


class CustomerMatchTest(unittest.TestCase):
	def setUp(self):
		frappe = types.ModuleType("frappe")
		frappe._ = lambda text: text
		frappe.whitelist = lambda *a, **k: (lambda fn: fn)
		frappe.db = mock.Mock()
		frappe.session = types.SimpleNamespace(user="cashier")
		utils = types.ModuleType("frappe.utils")
		utils.cint = lambda v: int(float(v or 0))
		utils.flt = lambda v, precision=None: round(float(v or 0), precision if precision is not None else 9)
		utils.getdate = utils.formatdate = lambda v: v
		utils.nowdate = lambda: "2026-12-29"
		utils.now_datetime = lambda: "2026-12-29 12:00:00"
		patcher = mock.patch.dict(sys.modules, {"frappe": frappe, "frappe.utils": utils})
		patcher.start()
		self.addCleanup(patcher.stop)
		for name in ("retail_store.pos.discounts", "retail_store.pos.access", "retail_store.pos.register_discounts"):
			sys.modules.pop(name, None)
			self.addCleanup(sys.modules.pop, name, None)
		# register_discounts imports access, which imports staff. Stub the light bits.
		access = types.ModuleType("retail_store.pos.access")
		access.check_profile = lambda *a, **k: None
		access.parse_json = lambda v, default=None: v if v is not None else default
		access.require_till = lambda: None
		sys.modules["retail_store.pos.access"] = access
		self.mod = importlib.import_module("retail_store.pos.register_discounts")
		self.frappe = frappe

	def test_unrestricted_rule_matches_anyone(self):
		self.assertTrue(self.mod.customer_matches_rule({"applicable_for": ""}, "Walk-in"))

	def test_customer_group_must_match(self):
		self.frappe.db.get_value.return_value = {"customer_group": "Employees", "territory": "Canada"}
		rule = {"applicable_for": "Customer Group", "customer_group": "Employees"}
		self.assertTrue(self.mod.customer_matches_rule(rule, "EMP-1"))
		self.frappe.db.get_value.return_value = {"customer_group": "Retail", "territory": "Canada"}
		self.assertFalse(self.mod.customer_matches_rule(rule, "WALK"))

	def test_named_customer_rule(self):
		rule = {"applicable_for": "Customer", "customer": "Jane"}
		self.assertTrue(self.mod.customer_matches_rule(rule, "Jane"))
		self.assertFalse(self.mod.customer_matches_rule(rule, "Other"))

	def test_promotions_ignore_role_limit(self):
		from retail_store.pos.discounts import discount_is_subject_to_role_limit, discount_limit_message

		self.assertFalse(discount_is_subject_to_role_limit("promotion"))
		self.assertTrue(discount_is_subject_to_role_limit("manual"))
		self.frappe.get_roles = mock.Mock(return_value=["Sales Associate"])
		self.frappe.get_meta = mock.Mock(return_value=types.SimpleNamespace(has_field=lambda f: True))
		self.frappe.db.get_single_value = lambda dt, f: None
		self.frappe.db.get_values = lambda *a, **k: ()
		self.assertIn("manager", discount_limit_message(25, "promotion").lower())
