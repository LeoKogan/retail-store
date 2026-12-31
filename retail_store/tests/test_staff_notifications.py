"""Offline tests for role-based staff notification subscriptions and short SMS reports."""

import copy
import datetime
import importlib
import json
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]


class D(dict):
	def __getattr__(self, key):
		if key.startswith("__"):
			raise AttributeError(key)
		return self.get(key)

	def __setattr__(self, key, value):
		self[key] = value


class Doc(D):
	db = None

	def save(self, ignore_permissions=False):
		return self.insert(ignore_permissions)

	def insert(self, ignore_permissions=False):
		if self.doctype == "Staff Notification Type":
			self.name = self.notification_name
		elif self.doctype == "Staff Notification Subscription":
			self.name = self.user
		table = Db.tables(self.doctype)
		table[self.name] = self
		return self

	def set(self, key, value):
		self[key] = [D(v) for v in value]


class Db:
	data = {}

	@classmethod
	def tables(cls, doctype):
		return cls.data.setdefault(doctype, {})

	def matches(self, row, filters):
		for key, value in (filters or {}).items():
			if isinstance(value, (list, tuple)) and value and value[0] == "in":
				if row.get(key) not in value[1]:
					return False
			elif row.get(key) != value:
				return False
		return True

	def rows(self, doctype):
		if doctype == "Staff Notification Access":
			return [dict(r, parent=t.name, parenttype="Staff Notification Type")
				for t in self.data.get("Staff Notification Type", {}).values() for r in t.get("allowed_roles") or []]
		if doctype == "Staff Notification Subscription Item":
			return [dict(r, parent=t.name, parenttype="Staff Notification Subscription", parentfield="subscriptions")
				for t in self.data.get("Staff Notification Subscription", {}).values() for r in t.get("subscriptions") or []]
		return list(self.data.get(doctype, {}).values())

	def lookup(self, doctype, key):
		if isinstance(key, dict):
			return next((D(r) for r in self.rows(doctype) if self.matches(r, key)), None)
		row = self.data.get(doctype, {}).get(key)
		return row

	def get_value(self, doctype, key, field="name", as_dict=False, for_update=False):
		row = self.lookup(doctype, key)
		if row is None:
			return None
		if isinstance(field, (list, tuple)):
			return D((f, row.get(f)) for f in field)
		return row.get(field)

	def set_value(self, doctype, key, field, value, update_modified=False):
		self.lookup(doctype, key)[field] = value

	def exists(self, doctype, key):
		return self.lookup(doctype, key) is not None

	def get_single_value(self, doctype, field):
		if doctype == "Retail Store Settings":
			return self.branding.get(field)
		if doctype == "Website Settings":
			return None
		return "https://sms.example.invalid" if self.gateway else None

	branding = {"brand_short_name": "Crafted"}

	gateway = True

	def add(self, doctype, **values):
		doc = Doc(values)
		doc.doctype = doctype
		self.tables(doctype)[doc.get("name") or values.get("notification_name")] = doc
		return doc


class NotificationTest(unittest.TestCase):
	def setUp(self):
		Db.data = {}
		self.db = Db()
		f = self.f = types.ModuleType("frappe")
		utils = types.ModuleType("frappe.utils")
		utils.flt = lambda v, precision=None: round(float(v or 0), precision if precision is not None else 9)
		utils.cint = lambda v: int(float(v or 0))
		utils.get_datetime = lambda v: v if isinstance(v, datetime.datetime) else datetime.datetime.fromisoformat(str(v))
		utils.get_system_timezone = lambda: "America/Edmonton"
		utils.add_days = utils.today = mock.Mock()
		utils.getdate = datetime.date.fromisoformat
		utils.escape_html = lambda x: x
		f.utils = utils
		f._ = lambda text: text
		f._dict = D
		self.whitelist = {}

		def whitelist(*args, **kwargs):
			def wrap(fn):
				self.whitelist[fn.__name__] = kwargs
				return fn
			return wrap

		f.whitelist = whitelist
		f.PermissionError = PermissionError
		f.db = self.db
		f.session = D(user="ana@example.com")
		f.sendmail = mock.Mock()
		f.log_error = mock.Mock()
		f.get_traceback = lambda: "traceback"
		roles = self.roles = {}
		f.get_roles = lambda user: list(roles.get(user, [])) + ["All"]

		def throw(message, *args):
			raise ValueError(message)

		f.throw = throw

		def get_all(doctype, filters=None, fields=None, **kwargs):
			return [D(r) if not isinstance(r, Doc) else r for r in self.db.rows(doctype) if self.db.matches(r, filters)]

		f.get_all = get_all
		f.new_doc = lambda doctype: Doc(doctype=doctype)
		f.get_doc = lambda *args: Doc(copy.deepcopy(args[0])) if isinstance(args[0], dict) else self.db.lookup(*args)
		f.only_for = mock.Mock()

		sms = types.ModuleType("frappe.core.doctype.sms_settings.sms_settings")
		self.sms = sms.send_sms = mock.Mock()
		modules = {
			"frappe": f,
			"frappe.utils": utils,
			"frappe.core": types.ModuleType("frappe.core"),
			"frappe.core.doctype": types.ModuleType("frappe.core.doctype"),
			"frappe.core.doctype.sms_settings": types.ModuleType("frappe.core.doctype.sms_settings"),
			"frappe.core.doctype.sms_settings.sms_settings": sms,
		}
		patcher = mock.patch.dict(sys.modules, modules)
		patcher.start()
		self.addCleanup(patcher.stop)
		for name in ("backfill", "goals", "sales_reports", "product_health", "staff_notifications", "staff"):
			module = "retail_store." + name
			sys.modules.pop(module, None)
			self.addCleanup(sys.modules.pop, module, None)

		for role in ("Employee", "Store Manager", "System Manager"):
			self.db.add("Role", name=role)
		self.user("ana@example.com", ["Employee"], "E-ANA", "403-555-0101")
		self.user("boss@example.com", ["Store Manager"], "E-BOSS", "403-555-0102")
		self.user("other@example.com", ["Consignor"], None, None)

		self.n = importlib.import_module("retail_store.staff_notifications")
		# The new documents record themselves when inserted.
		self.n.seed_defaults()
		# No mailbox is built in: a manager sets "Also send to" on each site.
		for t in self.db.data["Staff Notification Type"].values():
			self.assertFalse(t.also_send_to)
			t.also_send_to = "shop@example.com"
		self.sr = importlib.import_module("retail_store.sales_reports")
		self.ph = importlib.import_module("retail_store.product_health")

	def user(self, email, roles, employee, mobile):
		self.db.add("User", name=email, email=email, enabled=1)
		self.roles[email] = roles
		if employee:
			self.db.add("Employee", name=employee, user_id=email, status="Active", cell_number=mobile)

	def sales(self):
		return [
			D(store=True, outlet="W", outlet_label="CFM West", date=datetime.date(2026, 12, 31),
				stamp=datetime.datetime(2026, 12, 31, 18, 30), net=800),
			D(store=True, outlet="W", outlet_label="CFM West", date=datetime.date(2026, 12, 2),
				stamp=datetime.datetime(2026, 12, 2, 12, 0), net=2000),
		]

	def test_seed_defaults_and_keep_manager_changes(self):
		n = self.n
		types_ = self.db.data["Staff Notification Type"]
		self.assertEqual(set(types_), {n.HOURLY, n.NIGHTLY, n.PRODUCT_HEALTH, n.REGISTER_DISCREPANCY})
		self.assertEqual([r["role"] for r in types_[n.HOURLY].allowed_roles], ["Employee", "Store Manager"])
		for name in (n.NIGHTLY, n.PRODUCT_HEALTH, n.REGISTER_DISCREPANCY):
			self.assertEqual([r["role"] for r in types_[name].allowed_roles], ["Store Manager"])
		types_[n.HOURLY].also_send_to = ""
		n.seed_defaults()
		self.assertEqual(types_[n.HOURLY].also_send_to, "")
		settings = json.loads((ROOT / "retail_store/retail_store/doctype/retail_store_settings/retail_store_settings.json").read_text())
		fields = {x["fieldname"]: x for x in settings["fields"]}
		for name in ("hourly_report_enabled", "nightly_report_enabled", "product_health_email_enabled"):
			self.assertEqual(fields[name]["default"], "0")
		self.assertFalse(any(name.endswith("_report_recipients") for name in fields))

	def test_self_service_shows_only_allowed_types(self):
		n = self.n
		mine = n.get_my_notifications()
		self.assertEqual([x["name"] for x in mine["notifications"]], [n.HOURLY])
		self.assertEqual(mine["email"], "ana@example.com")
		self.assertEqual(mine["mobile"], "403-555-0101")
		self.f.session.user = "boss@example.com"
		self.assertEqual(len(n.get_my_notifications()["notifications"]), 4)
		for user in ("Guest", "other@example.com"):
			self.f.session.user = user
			with self.assertRaises(PermissionError):
				n.get_my_notifications()
			with self.assertRaises(PermissionError):
				n.save_my_notifications({})

	def test_save_checks_roles_and_methods(self):
		n = self.n
		self.assertEqual(self.whitelist["save_my_notifications"].get("methods"), ["POST"])
		with self.assertRaises(PermissionError):
			n.save_my_notifications({n.NIGHTLY: ["Email"]})
		self.db.data["Staff Notification Type"][n.HOURLY].allowed_roles[0]["allow_sms"] = 0
		with self.assertRaises(PermissionError):
			n.save_my_notifications({n.HOURLY: ["SMS"]})
		with self.assertRaises(ValueError):
			n.save_my_notifications({n.HOURLY: ["Email"]}, mobile="not a phone")
		saved = n.save_my_notifications(json.dumps({n.HOURLY: ["Email"]}), mobile="403 555 0199")
		self.assertEqual(saved["notifications"][0]["selected"], ["Email"])
		sub = self.db.data["Staff Notification Subscription"]["ana@example.com"]
		self.assertEqual(sub.mobile, "+14035550199")
		self.assertEqual(self.db.data["Employee"]["E-ANA"].cell_number, "403-555-0101")
		sub.enabled = 0
		with self.assertRaises(ValueError):
			n.save_my_notifications({n.HOURLY: []})

	def test_roles_rechecked_at_send_time(self):
		n = self.n
		n.save_my_notifications({n.HOURLY: ["Email", "SMS"]})
		subs = n.get_subscribers(n.HOURLY)
		self.assertEqual(subs["Email"], ["shop@example.com", "ana@example.com"])
		self.assertEqual(subs["SMS"], ["+14035550101"])
		self.roles["ana@example.com"] = []
		subs = n.get_subscribers(n.HOURLY)
		self.assertEqual(subs["Email"], ["shop@example.com"])
		self.assertEqual(subs["SMS"], [])
		self.roles["ana@example.com"] = ["Employee"]
		self.db.data["User"]["ana@example.com"].enabled = 0
		self.assertEqual(n.get_subscribers(n.HOURLY)["SMS"], [])

	def test_missing_mobile_is_noted_and_skipped(self):
		n = self.n
		saved = n.save_my_notifications({n.HOURLY: ["SMS"]}, mobile="")
		self.assertIn("warning", saved)
		subs = n.get_subscribers(n.HOURLY, record_notes=True)
		self.assertEqual(subs["SMS"], [])
		self.assertIn("no mobile number", subs["missing"][0])
		sub = self.db.data["Staff Notification Subscription"]["ana@example.com"]
		self.assertIn("no mobile number", sub.delivery_note)
		self.f.log_error.assert_not_called()

	def test_sms_failure_does_not_stop_email(self):
		n = self.n
		n.save_my_notifications({n.HOURLY: ["Email", "SMS"]})
		self.sms.side_effect = RuntimeError("gateway down")
		settings = D(hourly_report_enabled=1)
		now = datetime.datetime(2026, 12, 31, 14, 5)
		with mock.patch.object(self.sr, "render_hourly_report", return_value=("Full email", True, False)), \
			mock.patch.object(self.sr, "render_hourly_text", return_value="Short text"):
			self.assertTrue(self.sr.send_hourly_report(now, settings))
		self.f.sendmail.assert_called_once()
		self.sms.assert_called_once_with(["+14035550101"], "Short text", success_msg=False)
		self.f.log_error.assert_called_once()

	def test_email_failure_does_not_stop_sms(self):
		n = self.n
		self.f.session.user = "boss@example.com"
		n.save_my_notifications({n.NIGHTLY: ["SMS"], n.PRODUCT_HEALTH: ["SMS"]})
		self.f.sendmail.side_effect = RuntimeError("mail down")
		now = datetime.datetime(2026, 12, 31, 23, 5)
		with mock.patch.object(self.sr, "render_nightly_report", return_value=("Nightly", [])), \
			mock.patch.object(self.sr, "render_nightly_text", return_value="Short nightly"):
			self.assertTrue(self.sr.send_nightly_report(now, D()))
		self.sms.assert_called_once_with(["+14035550102"], "Short nightly", success_msg=False)

		self.f.sendmail.reset_mock()
		self.f.sendmail.side_effect = None
		self.sms.reset_mock()
		self.f.get_cached_doc = lambda name: D(product_health_email_enabled=1, product_health_hour=10)
		issue = D(check="Negative stock")
		with mock.patch.object(self.sr, "store_now", return_value=now.replace(hour=10)), \
			mock.patch.object(self.ph, "find_issues", return_value=[issue]):
			self.assertTrue(self.ph.run_hourly())
		self.assertEqual(self.f.sendmail.call_args.kwargs["recipients"], ["shop@example.com"])
		self.assertIn("Negative stock 1", self.sms.call_args.args[1])

	def test_global_switch_off_sends_nothing(self):
		now = datetime.datetime(2026, 12, 31, 14, 5)
		self.assertFalse(self.sr.send_hourly_report(now, D(hourly_report_enabled=0)))
		self.f.sendmail.assert_not_called()
		self.sms.assert_not_called()

	def test_text_format_and_length(self):
		sr = self.sr
		now = datetime.datetime(2026, 12, 31, 19, 5)
		closures = [
			{"register": "West 1", "counted": 95, "expected": 100},
			{"register": "South 1", "counted": 50.5, "expected": 50},
		]
		with mock.patch.object(sr, "get_register_closes", return_value=(closures, [])):
			cash = sr.cash_difference_text(now, D(cash_difference_alert=1))
		self.assertEqual(cash, "Cash difference: West 1 short $5.00")
		today = [x for x in self.sales()]
		hourly = sr.build_hourly_text(now, today, {"W": 1000}, cash)
		self.assertEqual(
			hourly,
			"Crafted 19:05: today $800 / goal $1,000 (80%)\nCFM West $800/$1,000\nLast hour $800\n"
			"Cash difference: West 1 short $5.00",
		)
		nightly = sr.build_nightly_text(now.replace(hour=23), today)
		self.assertEqual(nightly, "Crafted Dec 31: day $800.00\nDec to date $2,800.00")
		many = [
			D(store=True, outlet=str(i), outlet_label="Magasin Été " + str(i), date=now.date(), stamp=now, net=10)
			for i in range(40)
		]
		long = sr.build_hourly_text(now, many, {}, cash)
		self.assertLessEqual(len(long), self.n.MAX_TEXT)
		self.assertTrue(long.isascii())
		self.assertTrue(long.endswith(cash))

	def test_preview_does_not_send(self):
		with mock.patch.object(self.sr, "render_hourly_text", return_value="Hourly"), \
			mock.patch.object(self.sr, "render_nightly_text", return_value="Nightly"), \
			mock.patch.object(self.sr, "store_now", return_value=datetime.datetime(2026, 12, 31, 19)):
			self.assertEqual(self.sr.preview_hourly_text()["message"], "Hourly")
			self.assertEqual(self.sr.preview_nightly_text()["message"], "Nightly")
		self.sms.assert_not_called()
		self.f.sendmail.assert_not_called()
