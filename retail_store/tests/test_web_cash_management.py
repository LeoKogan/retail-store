"""Web Cash management endpoint: current shift movements and the Close summary."""

import unittest
from datetime import date, timedelta
from types import SimpleNamespace
from unittest import mock
from unittest.mock import patch

try:
	import frappe
except ImportError as error:
	raise unittest.SkipTest("needs a bench") from error

from retail_store.tests.test_register_close_times import Row, matches


class Denied(Exception):
	pass


class TestWebCashManagement(unittest.TestCase):
	def setUp(self):
		import importlib
		import sys
		from retail_store import pos

		# Earlier test modules can replace the offline Frappe module.
		modules = mock.patch.dict(sys.modules)
		modules.start()
		self.addCleanup(modules.stop)
		for name in list(sys.modules):
			if name.startswith("retail_store.pos."):
				sys.modules.pop(name, None)
		original = dict(vars(pos))

		def restore():
			for name in list(vars(pos)):
				if name not in original:
					delattr(pos, name)
			vars(pos).update(original)

		self.addCleanup(restore)
		access = importlib.import_module("retail_store.pos.access")
		cash = importlib.import_module("retail_store.pos.cash")
		close_preview = importlib.import_module("retail_store.pos.close_preview")
		till_cash = importlib.import_module("retail_store.pos.till_cash")

		self.tc = till_cash
		self.cp = close_preview
		self.opening = Row(
			name="OPEN-1", pos_profile="Register", company="Company", user="a@example.com",
			docstatus=1, status="Open", period_start_date="2026-12-30 09:00:00",
			balance_details=[Row(mode_of_payment="Cash", opening_amount=100)],
		)
		self.data = {
			"Till Cash Movement": [
				self.movement("M1", "OPEN-1", "In", 20, "Change"),
				self.movement("M2", "OPEN-1", "Out", 15, "Bank deposit"),
				self.movement("M3", "OPEN-1", "Out", 99, "Cancelled", docstatus=2),
				self.movement("M4", "OPEN-1", "In", 88, "Draft", docstatus=0),
				self.movement("M5", "OPEN-0", "In", 500, "Previous shift"),
			],
			"Payment Entry": [Row(retail_opening_entry="OPEN-1", docstatus=1, paid_amount=5)],
			"Till Cash Reason": [
				Row(name="Change", reason_name="Change", direction="In", requires_note=0, enabled=1),
				Row(name="Bank deposit", reason_name="Bank deposit", direction="Out", requires_note=0, enabled=1),
			],
		}

		def get_all(doctype, filters=None, fields=None, **kwargs):
			return [Row(r) for r in self.data.get(doctype, []) if matches(r, filters)]

		def throw(message, exc=None, **kwargs):
			raise (exc or ValueError)(message)

		def get_doc(doctype, name):
			self.assertEqual((doctype, name), ("POS Opening Entry", "OPEN-1"))
			return self.opening

		def check_permission(doctype, perm, **kwargs):
			if kwargs.get("throw"):
				raise Denied(doctype)
			return False

		self.roles = ["Sales Associate"]
		db = SimpleNamespace(
			get_value=lambda dt, name=None, field=None, **kw: ("Cash" if name == "Cash" else "Bank") if dt == "Mode of Payment" else None,
			exists=lambda *a, **k: True,
			sql=lambda *a, **k: [("0",)],  # Blind Cash Count is off
		)
		self.add(patch.object(frappe, "get_all", side_effect=get_all, create=True))
		self.add(patch.object(frappe, "get_doc", side_effect=get_doc, create=True))
		self.add(patch.object(frappe, "db", db))
		self.add(patch.object(frappe, "get_system_settings", return_value="Banker's Rounding", create=True))
		self.add(patch.object(frappe, "throw", side_effect=throw, create=True))
		self.add(patch.object(frappe, "PermissionError", Denied, create=True))
		self.add(patch.object(frappe, "session", Row(user="a@example.com"), create=True))
		self.add(patch.object(frappe, "get_roles", side_effect=lambda *a, **k: self.roles, create=True))
		self.add(patch.object(frappe, "has_permission", side_effect=check_permission, create=True))
		self.add(patch.object(frappe, "get_cached_value", return_value="CAD", create=True))
		self.add(patch.object(frappe, "get_cached_doc", return_value=Row(name="Register"), create=True))
		self.add(patch.object(frappe.utils, "get_fullname", side_effect=lambda user: {"a@example.com": "Alice"}.get(user, user), create=True))
		self.add(patch.object(access, "require_till", return_value=None))
		self.add(patch.object(till_cash, "resolve_cash_mode_and_account", return_value=("Cash", "Cash - C")))
		self.add(patch.object(cash, "_", side_effect=lambda s: s))
		self.add(patch.object(till_cash, "_", side_effect=lambda s: s))
		self.add(patch.object(close_preview, "_profile_modes", return_value=[
			{"mode_of_payment": "Cash", "is_cash": True},
			{"mode_of_payment": "Helcim Card", "is_cash": False},
		]))
		self.processed = {"Cash": 40, "Helcim Card": 70}
		self.add(patch.object(close_preview, "processed_by_mode", side_effect=lambda opening: dict(self.processed)))
		self.add(patch("retail_store.pos.register._mode_hidden", return_value=False))

	def add(self, p):
		value = p.start()
		self.addCleanup(p.stop)
		return value

	def movement(self, name, opening, direction, amount, reason, docstatus=1):
		return Row(
			name=name, pos_opening_entry=opening, docstatus=docstatus, direction=direction,
			amount=amount, reason=reason, note=None, posted_by="a@example.com",
			posting_date=date(2026, 12, 30), posting_time=timedelta(hours=9, minutes=int(name[1:])),
		)

	def test_returns_only_submitted_movements_of_this_shift_newest_first(self):
		result = self.tc.get_web_cash_management("OPEN-1")
		self.assertEqual([m["name"] for m in result["movements"]], ["M2", "M1"])
		self.assertEqual([m["signed_amount"] for m in result["movements"]], [-15, 20])
		self.assertEqual(result["net_movement"], 5)
		self.assertEqual(result["movements"][0]["cashier_name"], "Alice")
		self.assertEqual(result["movements"][0]["posting_date"], "2026-12-30")
		self.assertEqual(result["movements"][0]["posting_time"], "9:02:00")
		self.assertEqual(result["pos_profile"], "Register")
		self.assertEqual(result["opening_time"], "2026-12-30 09:00:00")
		self.assertEqual(result["cashier_name"], "Alice")
		self.assertEqual(len(result["reasons"]), 2)

	def test_summary_matches_close_expected_cash(self):
		with patch.object(self.cp, "expected_rows", wraps=self.cp.expected_rows) as shared:
			result = self.tc.get_web_cash_management("OPEN-1")
		shared.assert_called_once()
		summary = result["summary"]
		self.assertEqual(summary, {
			"opening_float": 100, "cash_sales": 40, "pay_ins": 20, "pay_outs": 15,
			"deposits": 5, "expected_cash": 150, "other": 0,
		})
		close = self.cp.expected_rows(self.opening)
		self.assertEqual(summary["expected_cash"], next(r["expected_amount"] for r in close if r["is_cash"]))
		self.data["Till Cash Movement"].append(self.movement("M6", "OPEN-1", "Out", 10, "Petty cash"))
		after = self.tc.get_web_cash_management("OPEN-1")
		self.assertEqual(after["summary"]["pay_outs"], 25)
		self.assertEqual(after["summary"]["expected_cash"], 140)
		self.assertEqual(after["movements"][0]["name"], "M6")

	def test_empty_shift(self):
		self.data["Till Cash Movement"] = []
		self.data["Payment Entry"] = []
		self.processed = {}
		result = self.tc.get_web_cash_management("OPEN-1")
		self.assertEqual(result["movements"], [])
		self.assertEqual(result["summary"]["expected_cash"], 100)

	def test_access_and_closed_shift(self):
		self.roles = ["Consignor"]
		with self.assertRaises(Denied):
			self.tc.get_web_cash_management("OPEN-1")
		self.roles = ["Sales Associate"]
		self.opening.user = "b@example.com"
		with self.assertRaises(Denied):
			self.tc.get_web_cash_management("OPEN-1")
		self.opening.user = "a@example.com"
		self.opening.status = "Closed"
		with self.assertRaises(ValueError):
			self.tc.get_web_cash_management("OPEN-1")

	def test_desk_context_keeps_oldest_first(self):
		result = self.tc.get_till_cash_context("OPEN-1")
		self.assertEqual([m["name"] for m in result["movements"]], ["M1", "M2"])
