"""Offline tests for the personal time-off list on /clock."""

import importlib
import sys
import types
import unittest
from datetime import date
from unittest import mock


class Row(dict):
	__getattr__ = dict.get


class TimeOffTest(unittest.TestCase):
	def setUp(self):
		f = types.ModuleType("frappe")
		f._ = lambda s: s
		self.whitelist_options = []

		def whitelist(*args, **kwargs):
			self.whitelist_options.append(kwargs)
			return lambda fn: fn

		def throw(message, exc=ValueError):
			raise exc(message)

		f.whitelist = whitelist
		f.throw = throw
		f.PermissionError = type("PermissionError", (Exception,), {})
		f.session = types.SimpleNamespace(user="me@example.com")
		f.get_roles = mock.Mock(return_value=["Employee", "Store Associate"])
		f.log_error = mock.Mock()
		utils = types.ModuleType("frappe.utils")
		utils.today = lambda: "2026-12-29"
		utils.getdate = lambda v: v if isinstance(v, date) else date.fromisoformat(str(v)[:10])
		f.utils = utils

		self.employees = [
			Row(name="MINE", user_id="me@example.com", status="Active"),
			Row(name="THEIRS", user_id="other@example.com", status="Active"),
		]
		self.leaves = [
			self.leave("A", "MINE", "2027-01-05", "Open"),
			self.leave("B", "THEIRS", "2027-01-05", "Approved"),
			self.leave("C", "MINE", "2026-09-30", "Approved", docstatus=2),
			self.leave("D", "MINE", "2026-09-29", "Rejected"),
		]

		def get_all(doctype, filters, **kwargs):
			if doctype == "Employee":
				return [
					e.name for e in self.employees
					if e.user_id == filters["user_id"] and e.status == filters["status"]
				]
			self.assertEqual(doctype, "Leave Application")
			cutoff = filters["to_date"][1]
			return [
				r for r in self.leaves
				if r.employee == filters["employee"] and date.fromisoformat(r.to_date) >= cutoff
			]

		f.get_all = mock.Mock(side_effect=get_all)
		self.f = f
		patcher = mock.patch.dict(sys.modules, {"frappe": f, "frappe.utils": utils})
		patcher.start()
		self.addCleanup(patcher.stop)
		for name in ("retail_store.staff", "retail_store.api.time_off"):
			sys.modules.pop(name, None)
			self.addCleanup(sys.modules.pop, name, None)
		self.api = importlib.import_module("retail_store.api.time_off")

	def leave(self, name, employee, to_date, status, docstatus=0):
		return Row(
			name=name, employee=employee, from_date=to_date, to_date=to_date,
			leave_type="Blocked Time Off", half_day=0, half_day_date=None,
			total_leave_days=1, status=status, docstatus=docstatus,
		)

	def test_only_own_recent_and_upcoming_requests(self):
		result = self.api.get_my_time_off()
		self.assertTrue(result["has_employee"])
		self.assertEqual([r["name"] for r in result["requests"]], ["A", "C"])
		self.assertEqual([r["status"] for r in result["requests"]], ["Open", "Cancelled"])
		call = self.f.get_all.call_args_list[-1]
		self.assertEqual(call.kwargs["order_by"], "creation desc, name desc")
		self.assertNotIn("description", call.kwargs["fields"])
		self.f.log_error.assert_not_called()

	def test_managers_and_administrator_only_see_their_own(self):
		self.f.get_roles.return_value = ["Store Manager", "System Manager"]
		self.assertEqual([r["name"] for r in self.api.get_my_time_off()["requests"]], ["A", "C"])
		self.f.session.user = "Administrator"
		result = self.api.get_my_time_off()
		self.assertFalse(result["has_employee"])
		self.assertEqual(result["requests"], [])

	def test_guests_and_non_staff_are_refused(self):
		self.assertNotIn("allow_guest", self.whitelist_options[-1])
		self.assertEqual(self.whitelist_options[-1].get("methods"), ["GET"])
		self.f.session.user = "Guest"
		with self.assertRaises(self.f.PermissionError):
			self.api.get_my_time_off()
		self.f.session.user = "me@example.com"
		self.f.get_roles.return_value = ["Consignor"]
		with self.assertRaises(self.f.PermissionError):
			self.api.get_my_time_off()
		self.f.get_all.assert_not_called()

	def test_no_data_without_exactly_one_active_employee(self):
		self.employees[0]["status"] = "Left"
		self.assertEqual(self.api.get_my_time_off()["requests"], [])
		self.employees[0]["status"] = "Active"
		self.employees[1]["user_id"] = "me@example.com"
		result = self.api.get_my_time_off()
		self.assertFalse(result["has_employee"])
		self.assertEqual(result["requests"], [])
		self.assertFalse(any(c.args[0] == "Leave Application" for c in self.f.get_all.call_args_list))


if __name__ == "__main__":
	unittest.main()
