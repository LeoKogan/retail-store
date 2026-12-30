"""Offline tests for loyalty and behavior on a site without existing records."""

import datetime
import importlib
import json
import os
import sys
import types
import unittest
from unittest import mock


class D(dict):
	def __getattr__(self, key):
		try:
			return self[key]
		except KeyError:
			raise AttributeError(key)

	def __setattr__(self, key, value):
		self[key] = value


APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def fixture(name):
	with open(os.path.join(APP, "fixtures", name + ".json"), encoding="utf-8") as f:
		return json.load(f)


def make_frappe():
	f = types.ModuleType("frappe")
	f._ = lambda s: s
	f.whitelist = lambda *a, **k: (lambda fn: fn)
	f.has_permission = lambda *a, **k: True
	f.PermissionError = type("PermissionError", (Exception,), {})
	f.Redirect = type("Redirect", (Exception,), {})
	f.session = D(user="Administrator", csrf_token="token")
	f.local = D(flags=D())
	f.form_dict = D()
	f.response = D()
	f.errors = []
	f.created = []

	def throw(message, exc=Exception, **kwargs):
		raise exc(message)

	f.throw = throw
	f.log_error = lambda *a, **k: f.errors.append((a, k))
	f.get_all = mock.Mock(return_value=[])
	f.get_roles = mock.Mock(return_value=[])
	f.get_installed_apps = mock.Mock(return_value=["frappe", "erpnext", "hrms", "retail_store"])
	f.db = D(
		get_all=mock.Mock(return_value=[]),
		get_value=mock.Mock(return_value=None),
		get_default=mock.Mock(return_value=None),
		exists=mock.Mock(return_value=None),
		commit=mock.Mock(),
	)

	def get_doc(values):
		doc = D(values)
		doc.insert = lambda **kwargs: f.created.append(doc)
		return doc

	f.get_doc = lambda *args: D(is_permitted=lambda: True) if args[0] == "Page" else get_doc(*args)
	f.get_hooks = lambda *args: []
	f.get_installed_apps = lambda: ["frappe", "retail_store"]
	f.permissions = types.ModuleType("frappe.permissions")
	f.permissions.add_permission = f.permissions.update_permission_property = mock.Mock()
	f.scrub = lambda text: text.lower().replace(" ", "_")
	u = types.ModuleType("frappe.utils")
	u.flt = lambda value=0, precision=None: round(float(value or 0), precision) if precision is not None else float(value or 0)
	u.today = lambda: "2027-02-01"
	u.nowdate = u.today
	u.now = lambda: "2027-02-01 10:00:00"
	u.now_datetime = lambda: datetime.datetime(2027, 2, 1, 10, 0, 0)
	u.getdate = lambda value=None: datetime.date.fromisoformat(str(value or u.today())[:10])
	u.get_datetime = lambda value=None: value if isinstance(value, datetime.datetime) else datetime.datetime.fromisoformat(str(value))
	def add_to_date(value, **kw):
		kw.pop("as_datetime", None)
		kw.pop("as_string", None)
		return datetime.datetime.fromisoformat(str(value)) + datetime.timedelta(**kw)

	u.add_to_date = add_to_date
	u.get_url = lambda path="": "https://new-site.example" + (path or "")
	u.get_fullname = lambda user: user
	u.get_system_timezone = lambda: "UTC"
	u.time_diff_in_seconds = lambda a, b: (u.get_datetime(a) - u.get_datetime(b)).total_seconds()
	u.time_diff_in_hours = lambda a, b: u.time_diff_in_seconds(a, b) / 3600
	f.utils = u
	return f


class FreshSiteTest(unittest.TestCase):
	def setUp(self):
		self.f = make_frappe()
		self.patcher = mock.patch.dict(sys.modules, {"frappe": self.f, "frappe.utils": self.f.utils, "frappe.permissions": self.f.permissions})
		self.patcher.start()
		self.modules = ["retail_store.loyalty", "retail_store.staff", "retail_store.employee", "retail_store.menu", "retail_store.www.staff", "retail_store.retail_store.events.employee_checkin"]
		for m in self.modules:
			sys.modules.pop(m, None)

	def tearDown(self):
		for m in self.modules:
			sys.modules.pop(m, None)
		self.patcher.stop()

	def run_script(self, name, **extra):
		script = next(d["script"] for d in fixture("server_script") if d["name"] == name)
		env = {"frappe": self.f, "print": lambda *a, **k: None}
		env.update(extra)
		exec(compile(script, name, "exec"), env)
		return env

	def test_loyalty_uses_pre_tax_amount(self):
		loyalty = importlib.import_module("retail_store.loyalty")

		def get_value(dt, filters, fields=None, **kwargs):
			if dt == "Loyalty Program Collection":
				return 0.2
			return D(grand_total=105, total_taxes_and_charges=5, loyalty_amount=0)

		self.f.db.get_value = get_value
		doc = D(invoice_type="POS Invoice", invoice="INV-1", redeem_against=None, loyalty_points=525,
				loyalty_program="Any Program", loyalty_program_tier="Any Tier")
		doc.precision = lambda field: 2
		loyalty.earn_on_pre_tax_amount(doc)
		self.assertEqual(doc.purchase_amount, 100)
		self.assertEqual(doc.loyalty_points, 500)

	def test_loyalty_skips_redemptions(self):
		loyalty = importlib.import_module("retail_store.loyalty")
		doc = D(invoice_type="Sales Invoice", invoice="INV-1", redeem_against="X", loyalty_points=-10)
		loyalty.earn_on_pre_tax_amount(doc)
		self.assertEqual(doc.loyalty_points, -10)

	def test_staff_portal(self):
		self.f.db.get_value = lambda *args, **kwargs: "System User"
		staff = importlib.import_module("retail_store.www.staff")
		self.f.session.user = "employee"
		self.f.get_roles.return_value = ["Employee"]
		context = D()
		staff.get_context(context)
		routes = [c["route"] for section in context.staff_sections for c in section["cards"]]
		self.assertIn("/clock", routes)
		self.assertNotIn("/desk/point-of-sale", routes)

	def test_staff_portal_denies_non_staff(self):
		staff = importlib.import_module("retail_store.www.staff")
		self.f.session.user = "visitor"
		self.f.get_roles.return_value = ["Customer"]
		with self.assertRaises(self.f.PermissionError):
			staff.get_context(D())

	def test_new_employee_gets_a_preferred_name(self):
		employee = importlib.import_module("retail_store.employee")
		doc = D(name="EMP-1", first_name="Test", employee_name="Test Employee")
		employee.set_preferred_name(doc)
		self.assertEqual(doc.preferred_name, "Test")
		doc.preferred_name = "Tess"
		employee.set_preferred_name(doc)
		self.assertEqual(doc.preferred_name, "Tess")

	def test_pay_fields_are_only_for_managers_and_hr(self):
		employee = importlib.import_module("retail_store.employee")
		fields = {d["fieldname"]: d for d in fixture("custom_field") if d["dt"] == "Employee"}
		for name in ("retail_commission_rate", "personal_commission_rate", "pay_type", "rate_per_hour"):
			self.assertEqual(fields[name]["permlevel"], employee.PAY_LEVEL)
		# Frappe HR lets everybody with the role Employee read level 1.
		self.assertGreater(employee.PAY_LEVEL, 1)
		self.assertNotIn("Employee", employee.PAY_RIGHTS)
		self.assertEqual({r for r, rights in employee.PAY_RIGHTS.items() if "write" in rights}, {"HR User", "HR Manager"})

	def test_scheduled_jobs_without_payroll_periods(self):
		for name in [
			"Create Temporary Timesheet for Employees working",
			"Retail Store Sales Commissions Hourly Calculation",
			"Roll Store Shifts to Next Payroll Period",
			"Retail Alert on Missed Clock-In",
			"Clock Out Employee After shift is over",
			"Create Employee Daily Duties list",
		]:
			with self.subTest(name=name):
				self.run_script(name)
		self.assertEqual(self.f.errors, [])
		self.assertEqual(self.f.created, [])

	def test_sales_target_without_payroll_period(self):
		doc = D(sales_target_date="2027-02-01", payroll_period="old")
		self.run_script("Assign Payroll Period to Sales Target", doc=doc)
		self.assertIsNone(doc.payroll_period)

	def test_outlets_field_is_standard(self):
		with open(os.path.join(APP, "retail_store", "doctype", "store_outlets", "store_outlets.json"), encoding="utf-8") as f:
			outlets = json.load(f)
		field = next(x for x in outlets["fields"] if x["fieldname"] == "show_in_shift_schedule")
		self.assertEqual(field["fieldtype"], "Check")
		self.assertIn("show_in_shift_schedule", outlets["field_order"])
