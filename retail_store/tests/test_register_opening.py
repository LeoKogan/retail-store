"""Offline tests for blocking web register sales when the shared opening is outdated."""

import ast
import importlib.util
import shutil
import subprocess
import sys
import unittest
from datetime import date, datetime
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]


class Row(dict):
	def __getattr__(self, key):
		return self.get(key)

	def __setattr__(self, key, value):
		self[key] = value


def module(name, **values):
	m = ModuleType(name)
	m.__dict__.update(values)
	m.__path__ = []
	return m


class TestRegisterOpeningStatus(unittest.TestCase):
	def setUp(self):
		self.now = datetime(2026, 12, 30, 12, 0, 0)
		self.user = "cashier@example.com"
		self.permissions = {
			("POS Opening Entry", "create"): True,
			("POS Opening Entry", "submit"): True,
			("POS Closing Entry", "submit"): False,
		}
		self.shift = Row(
			name="POS-OPE-2026-00003", pos_profile="Till", company="Company",
			period_start_date=datetime(2026, 12, 30, 9, 0), user=self.user,
		)
		self.openings = [self.shift]
		self.closed = False
		self.messages = []

		class ValidationError(Exception):
			pass

		def throw(message=None, exc=ValidationError, **kwargs):
			if "msg" in kwargs:
				message = kwargs["msg"]
			if not frappe.flags.mute_messages:
				self.messages.append(message)
			raise exc(message)

		def getdate(value=None):
			if not value:
				return self.now.date()
			if isinstance(value, datetime):
				return value.date()
			if isinstance(value, date):
				return value
			return datetime.fromisoformat(str(value)).date()

		frappe = module(
			"frappe",
			ValidationError=ValidationError,
			flags=SimpleNamespace(mute_messages=False),
			session=SimpleNamespace(user=self.user),
		)
		frappe.throw = throw
		setattr(frappe, "_", lambda value: value)
		frappe.whitelist = lambda *a, **k: (a[0] if a and callable(a[0]) else (lambda fn: fn))
		frappe.has_permission = lambda doctype, ptype: self.permissions.get((doctype, ptype), False)
		frappe.db = SimpleNamespace(
			exists=lambda *a, **k: self.closed,
			get_single_value=lambda *a, **k: "yyyy-mm-dd",
		)
		frappe.utils = module(
			"frappe.utils",
			getdate=getdate,
			now_datetime=lambda: self.now,
			get_system_timezone=lambda: "America/Edmonton",
			strip_html=lambda value: value,
		)
		self.frappe = frappe

		# On a bench, exercise the installed ERPNext method itself.
		try:
			from erpnext.accounts.doctype.sales_invoice import sales_invoice as real_sales
		except ImportError:
			real_sales = None

		test = self

		class FallbackSalesInvoice:
			def validate_pos_opening_entry(self):
				entries = [o for o in test.openings if o.pos_profile == self.pos_profile]
				if not entries:
					frappe.throw("POS Opening Entry Missing")
				if len(entries) > 1:
					frappe.throw("Multiple POS Opening Entry")
				if getdate(entries[0].period_start_date) != getdate():
					frappe.throw("POS Opening Entry is outdated.")

		if real_sales is not None:
			real = real_sales.SalesInvoice.validate_pos_opening_entry

			def get_all(doctype, **kwargs):
				filters = kwargs.get("filters", {})
				return [
					Row(name=o.name, period_start_date=o.period_start_date)
					for o in test.openings if o.pos_profile == filters.get("pos_profile")
				]

			for name, replacement in (("frappe", frappe), ("getdate", getdate)):
				p = patch.object(real_sales, name, replacement)
				p.start()
				self.addCleanup(p.stop)
			frappe.get_all = get_all
			validator = real
		else:
			validator = FallbackSalesInvoice.validate_pos_opening_entry

		self.validated = []

		def validate(probe):
			test.validated.append(probe.pos_profile)
			return validator(probe)

		sales = module("erpnext.accounts.doctype.sales_invoice.sales_invoice",
		               SalesInvoice=type("SalesInvoice", (), {"validate_pos_opening_entry": validate}))

		def current(user=None, pos_profile=None):
			return test.openings[0] if test.openings else None

		register_stub = module(
			"retail_store.pos.register",
			_open_shift=current,
			_preferred_profile=lambda profiles, shift: profiles[0] if profiles else None,
		)
		self.check_profile = Mock()
		self.require_till = Mock()
		stubs = {
			"frappe": frappe,
			"frappe.utils": frappe.utils,
			"erpnext": module("erpnext"),
			"erpnext.accounts": module("erpnext.accounts"),
			"erpnext.accounts.doctype": module("erpnext.accounts.doctype"),
			"erpnext.accounts.doctype.sales_invoice": module("erpnext.accounts.doctype.sales_invoice"),
			"erpnext.accounts.doctype.sales_invoice.sales_invoice": sales,
			"retail_store.pos.register": register_stub,
			"retail_store.pos.access": module(
				"retail_store.pos.access", check_profile=self.check_profile, require_till=self.require_till
			),
			"retail_store.pos.cash": module("retail_store.pos.cash", list_pos_profiles=lambda: ["Till"]),
		}
		p = patch.dict(sys.modules, stubs)
		p.start()
		self.addCleanup(p.stop)

		# "from package import module" also consults attributes on the parent package.
		import retail_store.pos as pos
		for name in ("register", "access", "cash"):
			p = patch.object(pos, name, stubs["retail_store.pos." + name], create=True)
			p.start()
			self.addCleanup(p.stop)

		spec = importlib.util.spec_from_file_location(
			"retail_store.pos._opening_status_under_test", ROOT / "pos" / "opening_status.py"
		)
		self.mod = importlib.util.module_from_spec(spec)
		spec.loader.exec_module(self.mod)
		sys.modules["retail_store.pos.opening_status"] = self.mod
		p = patch.object(pos, "opening_status", self.mod, create=True)
		p.start()
		self.addCleanup(p.stop)

	def outdated(self):
		self.shift.period_start_date = datetime(2026, 12, 29, 9, 0)

	def status(self):
		return self.mod.opening_status(self.openings[0] if self.openings else None, "Till")

	def test_today_is_ok_and_uses_erpnext(self):
		status = self.status()
		self.assertEqual(status["status"], "ok")
		self.assertFalse(status["blocked"])
		self.assertEqual(self.validated, ["Till"])
		self.mod.require_current_opening("Till")

	def test_previous_day_is_outdated_without_popup_messages(self):
		self.outdated()
		status = self.status()
		self.assertEqual(status["status"], "outdated")
		self.assertTrue(status["blocked"])
		self.assertEqual(
			status["message"],
			"This register was opened on 2026-12-29 and must be closed before selling. Close register, then open a new one",
		)
		self.assertEqual(self.messages, [])
		self.assertFalse(self.frappe.flags.mute_messages)
		with self.assertRaises(self.mod.OutdatedOpeningError):
			self.mod.require_current_opening("Till")

	def test_midnight_and_future_dates_follow_erpnext(self):
		self.now = datetime(2026, 12, 30, 23, 59, 59)
		self.assertEqual(self.status()["status"], "ok")
		self.assertEqual(self.status()["ms_to_midnight"], 1000)
		self.now = datetime(2026, 12, 31, 0, 0, 0)
		self.assertEqual(self.status()["status"], "outdated")
		self.shift.period_start_date = datetime(2027, 1, 1, 9, 0)
		self.assertEqual(self.status()["status"], "outdated")

	def test_missing_and_closed(self):
		self.openings = []
		self.assertEqual(self.status()["status"], "missing")
		self.closed = True
		self.assertEqual(self.status()["status"], "closed")

	def test_shared_register_close_permissions(self):
		self.outdated()
		self.assertTrue(self.status()["can_close"])
		self.shift.user = "colleague@example.com"
		self.assertFalse(self.status()["can_close"])
		self.permissions[("POS Closing Entry", "submit")] = True
		self.assertTrue(self.status()["can_close"])
		self.permissions[("POS Opening Entry", "submit")] = False
		self.assertFalse(self.status()["can_open"])

	def test_multiple_openings_are_blocked(self):
		self.openings.append(Row({**self.shift, "name": "POS-OPE-2026-00004"}))
		status = self.status()
		self.assertEqual(status["status"], "invalid")
		self.assertTrue(status["blocked"])
		with self.assertRaises(self.frappe.ValidationError):
			self.mod.require_current_opening("Till")

	def test_status_endpoint_checks_access(self):
		status = self.mod.get_opening_status("Till")
		self.assertEqual(status["status"], "ok")
		self.require_till.assert_called_once()
		self.check_profile.assert_called_once_with("Till")

	def endpoints(self):
		tree = ast.parse((ROOT / "pos" / "register.py").read_text())
		names = {
			"_need_shift", "sale_opening_error", "search_items", "get_item", "price_cart",
			"park_sale", "take_payment", "submit_sale", "retrieve_sale", "apply_coupon",
		}
		nodes = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in names]
		for n in nodes:
			n.decorator_list = []
		draft = Row(pos_profile="Till", retail_device_id="browser")
		self.build = Mock()
		scope = {
			"frappe": self.frappe,
			"_": lambda value: value,
			"require_till": Mock(),
			"check_profile": Mock(),
			"_profile_doc": Mock(return_value=Row(name="Till")),
			"_open_shift": lambda pos_profile=None: self.openings[0] if self.openings else None,
			"opening_status": self.mod.opening_status,
			"require_current_opening": self.mod.require_current_opening,
			"parse_json": lambda value, default=None: value or {},
			"_build_invoice": self.build,
			"_serialize_item": Mock(return_value={"item_code": "ITEM"}),
			"_get_draft": Mock(return_value=draft),
			"is_card_mode": lambda mode: False,
			"money": lambda value: float(value),
			"cint": lambda value: int(value or 0),
		}
		exec(compile(ast.fix_missing_locations(ast.Module(body=nodes, type_ignores=[])), "register.py", "exec"), scope)
		return scope

	def test_sale_endpoints_refuse_outdated_opening(self):
		self.outdated()
		e = self.endpoints()
		cart = {"pos_profile": "Till", "device_id": "browser", "items": [{"item_code": "ITEM"}]}
		exchange = module("retail_store.pos.exchange", preview_exchange=Mock())
		self.purchases = []
		helcim = module(
			"retail_store.pos.helcim",
			_purchases=lambda name: self.purchases,
			_saved_cart=lambda doc: {},
			is_legacy_card_draft=lambda doc: False,
		)
		import retail_store.pos as pos
		with patch.dict(sys.modules, {
			"retail_store.pos.exchange": exchange,
			"retail_store.pos.helcim": helcim,
		}), patch.object(pos, "exchange", exchange, create=True), patch.object(pos, "helcim", helcim, create=True):
			actions = [
				lambda: e["search_items"]("ITEM", "Till"),
				lambda: e["get_item"]("ITEM", "Till"),
				lambda: e["price_cart"](cart),
				lambda: e["park_sale"](cart),
				lambda: e["take_payment"](cart, {"mode_of_payment": "Cash", "amount": 10}),
				lambda: e["submit_sale"](cart),
				lambda: e["submit_sale"](cart, on_account=1),
				lambda: e["retrieve_sale"]("DRAFT", "browser"),
				lambda: e["apply_coupon"](cart, "PROMO"),
			]
			for index, action in enumerate(actions):
				with self.subTest(action=index):
					with self.assertRaises(self.mod.OutdatedOpeningError):
						action()
		self.build.assert_not_called()

	def test_current_item_is_allowed_and_opening_is_required_for_payment(self):
		e = self.endpoints()
		self.assertEqual(e["get_item"]("ITEM", "Till"), {"item_code": "ITEM"})
		self.assertEqual(e["_need_shift"]("Till").name, self.shift.name)
		self.openings = []
		with self.assertRaisesRegex(self.frappe.ValidationError, "Open the register before taking a payment"):
			e["_need_shift"]("Till")

	@unittest.skipUnless(shutil.which("node"), "needs node")
	def test_browser_opening_lock(self):
		result = subprocess.run(
			[shutil.which("node"), str(Path(__file__).with_name("test_register_opening.js"))],
			capture_output=True, text=True, timeout=30,
		)
		self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == "__main__":
	unittest.main()
