"""Offline tests: portal users such as consignors must not reach staff data."""

import glob
import importlib
import json
import os
import sys
import types
import unittest
from unittest import mock

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class StaffAccessTest(unittest.TestCase):
	def setUp(self):
		f = types.ModuleType("frappe")
		f._ = lambda s: s
		f.whitelist = lambda *a, **k: lambda fn: fn
		f.PermissionError = type("PermissionError", (Exception,), {})
		f.session = types.SimpleNamespace(user="me@example.com")
		f.flags = types.SimpleNamespace(in_web_form=True)
		f.get_roles = mock.Mock(return_value=[])
		f.db = mock.Mock()
		self.f = f
		patcher = mock.patch.dict(sys.modules, {"frappe": f})
		patcher.start()
		self.addCleanup(patcher.stop)
		sys.modules.pop("retail_store.staff", None)
		self.staff = importlib.import_module("retail_store.staff")

	def test_only_staff_pass_the_page_check(self):
		self.f.get_roles.return_value = ["Consignor", "All"]
		with self.assertRaises(self.f.PermissionError):
			self.staff.check_staff_access()
		self.f.get_roles.return_value = ["Store Associate", "All"]
		self.staff.check_staff_access()

	def test_web_form_only_for_own_employee(self):
		doc = types.SimpleNamespace(employee="EMP-1", is_new=lambda: True)
		self.f.get_roles.return_value = ["Employee"]
		self.f.db.get_value.return_value = "other@example.com"
		with self.assertRaises(self.f.PermissionError):
			self.staff.validate_web_form_employee(doc)
		self.f.db.get_value.return_value = "me@example.com"
		self.staff.validate_web_form_employee(doc)

	def test_time_off_form_fills_in_the_rest(self):
		def request(**kw):
			fields = dict(employee=None, leave_approver=None, leave_type=None, posting_date=None, status="Approved")
			return types.SimpleNamespace(**{**fields, **kw})

		self.f.utils = types.SimpleNamespace(today=lambda: "2026-12-29")
		self.f.throw = mock.Mock(side_effect=ValueError)
		me = types.SimpleNamespace(name="EMP-1", leave_approver="boss@example.com")
		self.f.get_all = mock.Mock(return_value=[me])
		doc = request(is_new=lambda: True)
		self.staff.set_web_form_leave_details(doc)
		self.assertEqual(
			(doc.employee, doc.leave_approver, doc.leave_type, doc.posting_date, doc.status),
			("EMP-1", "boss@example.com", "Blocked Time Off", "2026-12-29", "Open"),
		)
		# Nobody approves their own request by editing it on the website.
		doc = request(is_new=lambda: False)
		self.staff.set_web_form_leave_details(doc)
		self.assertEqual(doc.status, "Open")
		self.f.get_all.return_value = []
		with self.assertRaises(ValueError):
			self.staff.set_web_form_leave_details(request(is_new=lambda: True))

	def test_checkin_for_others_needs_a_manager(self):
		self.f.flags.in_web_form = False
		doc = types.SimpleNamespace(employee="EMP-1", is_new=lambda: True)
		self.f.db.get_value.return_value = "other@example.com"
		self.f.get_roles.return_value = ["Employee", "Store Associate", "Consignor Manager"]
		with self.assertRaises(self.f.PermissionError):
			self.staff.validate_checkin_employee(doc)
		self.f.get_roles.return_value = ["Store Manager"]
		self.staff.validate_checkin_employee(doc)

	def test_a_colleagues_checkin_cannot_be_taken_over(self):
		self.f.flags.in_web_form = False
		doc = types.SimpleNamespace(
			doctype="Employee Checkin", name="CHK-1", employee="MINE", is_new=lambda: False
		)
		self.f.get_roles.return_value = ["Employee"]
		users = {"MINE": "me@example.com", "THEIRS": "other@example.com"}
		for saved, allowed in (("THEIRS", False), ("MINE", True)):
			self.f.db.get_value = lambda dt, name, field, saved=saved: (
				saved if dt == "Employee Checkin" else users[name]
			)
			if allowed:
				self.staff.validate_checkin_employee(doc)
			else:
				with self.assertRaises(self.f.PermissionError):
					self.staff.validate_checkin_employee(doc)

	def test_every_staff_page_checks_access(self):
		with open(os.path.join(APP, "fixtures", "web_page.json"), encoding="utf-8") as f:
			for page in json.load(f):
				self.assertIn("retail_store.staff.check_staff_access", page.get("context_script") or "", page["name"])

	def test_no_doctype_is_open_to_all(self):
		# The All role includes website users.
		for path in glob.glob(os.path.join(APP, "retail_store", "doctype", "*", "*.json")):
			with open(path, encoding="utf-8") as f:
				roles = [p["role"] for p in json.load(f).get("permissions", [])]
			self.assertNotIn("All", roles, path)


if __name__ == "__main__":
	unittest.main()
