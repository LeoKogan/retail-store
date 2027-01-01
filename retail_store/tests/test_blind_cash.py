"""Offline tests for Blind Cash Count, including server-side response filtering."""

import ast
import copy
import json
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

try:
	from . import test_register_slips as base
except ImportError:
	import test_register_slips as base

D = base.D


def functions(relative, names, env):
	"""Run the actual endpoint functions with the surrounding Frappe services mocked."""
	tree = ast.parse((base.ROOT / relative).read_text())
	selected = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in names]
	assert {n.name for n in selected} == set(names)
	for n in selected:
		n.decorator_list = []
	future = ast.parse("from __future__ import annotations").body
	exec(compile(ast.Module(body=future + selected, type_ignores=[]), str(base.ROOT / relative), "exec"), env)
	return env


class BlindCashTest(unittest.TestCase):
	def setUp(self):
		self.t = base.RegisterFeatureTest()
		self.t.setUp()
		self.addCleanup(self.t.doCleanups)
		t = self.t
		self.f = t.frappe = t.f
		f = self.f
		self.roles = ["Sales Associate"]
		self.stored = ["1"]
		f.get_roles = lambda user=None: self.roles
		self.writes = []

		def sql(query, args):
			self.assertEqual(args, ("Retail Store Settings", "blind_cash_count"))
			return [(v,) for v in self.stored]

		def set_single(doctype, field, value, **kw):
			self.writes.append((doctype, field, value))
			self.stored = [str(value)]

		f.db.sql = sql
		f.db.set_single_value = set_single
		f.clear_document_cache = Mock()
		f.utils.get_fullname = lambda user: user

		t.opening.company = "Example Company"
		t.opening.balance_details[0].mode_of_payment = "Cash"
		t.opening.user = "cashier@example.com"
		self.preview = [
			D(mode_of_payment="Cash", is_cash=True, opening_amount=100, expected_amount=200,
				counted_amount=0, difference=-200, system_tracked=False),
			D(mode_of_payment="Card", is_cash=False, opening_amount=0, expected_amount=50,
				counted_amount=50, difference=0, system_tracked=False),
		]
		self.warnings = {
			"available": False, "card_close_blocked": True,
			"card_check_issues": [{"kind": "unavailable", "warning": "A Store Manager must acknowledge this."}],
		}
		self.movements = [D(direction="In", amount=20, reason="Change", posted_by="cashier@example.com")]

		def expected_rows(opening, breakdown=None):
			if breakdown is not None:
				breakdown.update(opening_float=100, cash_sales=118, pay_ins=20, pay_outs=38,
					deposits=0, other=0, expected_cash=200)
			return copy.deepcopy(self.preview)

		common = dict(frappe=f, flt=base.flt, __name__="retail_store.pos.test")
		self.cp = functions("pos/close_preview.py", {"get_open_close_context"}, dict(
			common,
			require_till=lambda: None,
			check_profile=lambda name: None,
			_load_open_entry=lambda name: t.opening,
			expected_rows=expected_rows,
			_next_closure_number=lambda c: 1,
			_company_currency=lambda c: "CAD",
			web_denominations=lambda: [],
			exchange_clearing_summary=lambda o: {"exchange_clearing_net": 0, "exchange_clearing_warning": ""},
			discounts_by_cashier=lambda o: [],
			open_price_sales_by_cashier=lambda o: [],
			check_close=lambda o: self.warnings,
			shift_return_totals=lambda o: {"returns_count": 1, "returns_total": 7, "exchanges_count": 0, "exchanges_total": 0},
			get_submitted_movements=lambda name: copy.deepcopy(self.movements),
		))
		sys.modules["retail_store.pos"].close_preview = SimpleNamespace(expected_rows=expected_rows)
		reg = sys.modules["retail_store.pos.register"]
		reg._open_shift = lambda pos_profile=None: t.opening
		reg.count_parked_for_shift = lambda name: {"count": 0}
		cash = sys.modules["retail_store.pos.cash"]
		cash._load_open_entry = lambda name: t.opening

		self.tc = functions("pos/till_cash.py", {"get_till_cash_context", "get_web_cash_management"}, dict(
			common,
			check_manager_role=lambda: None,
			get_open_pos_opening_entry=lambda name: t.opening,
			resolve_cash_mode_and_account=lambda *a, **k: ("Cash", "Cash - C"),
			get_submitted_movements=lambda name: copy.deepcopy(self.movements),
			signed_amount=lambda m: m["amount"] if m["direction"] == "In" else -m["amount"],
			can_choose_contra_account=lambda: False,
		))

	def mode(self, enabled):
		self.stored = ["1" if enabled else "0"]

	def configure_close(self):
		f, t = self.f, self.t

		class Closing(D):
			def append(inner, field, value):
				row = D(value)
				inner[field].append(row)
				return row

			def insert(inner):
				self.events.append("insert")

			def submit(inner):
				inner.docstatus = 1
				self.events.append("submit")
				t.closing.payment_reconciliation = inner.payment_reconciliation

			def add_comment(inner, *args):
				pass

		self.events = []
		self.recorded = []

		def make(opening):
			self.closing = Closing(
				name="CLOSE-1", status="Submitted", docstatus=0, grand_total=248, flags=D(),
				payment_reconciliation=[
					D(mode_of_payment="Cash", opening_amount=0, expected_amount=100, closing_amount=0),
					D(mode_of_payment="Card", opening_amount=0, expected_amount=50, closing_amount=0),
				],
			)
			return self.closing

		erp = [
			"erpnext.accounts", "erpnext.selling",
			"erpnext.accounts.doctype", "erpnext.accounts.doctype.pos_closing_entry",
			"erpnext.accounts.doctype.pos_closing_entry.pos_closing_entry",
		]
		for name in erp:
			if name not in sys.modules:
				sys.modules[name] = base.module(name)
		sys.modules[erp[-1]].make_closing_entry_from_opening = make
		sys.modules["retail_store.pos.helcim_close_check"].enforce_close = Mock()
		self.enforce = sys.modules["retail_store.pos.helcim_close_check"].enforce_close
		env = functions("pos/cash.py", {"close_register"}, dict(
			frappe=f, flt=base.flt, _=lambda x: x,
			_load_open_entry=lambda name: t.opening,
			_profile_modes=lambda p: [{"mode_of_payment": "Cash", "is_cash": True}],
			_record_count=lambda **kw: self.recorded.append(kw),
			_company_currency=lambda c: "CAD",
		))
		return env["close_register"]

	def test_setting_and_migration_default_to_on(self):
		data = json.loads((base.ROOT / "retail_store/doctype/retail_store_settings/retail_store_settings.json").read_text())
		field = next(x for x in data["fields"] if x["fieldname"] == "blind_cash_count")
		self.assertEqual((field["label"], field["fieldtype"], field["default"]), ("Blind Cash Count", "Check", "1"))
		self.assertTrue(field["description"])
		self.assertIn("blind_cash_count", data["field_order"])
		self.assertIn("retail_store.patches.v0_8.enable_blind_cash_count", (base.ROOT / "patches.txt").read_text().splitlines())
		migration = base.load("blind_patch_test", "patches/v0_8/enable_blind_cash_count.py")
		self.stored = []
		blind = base.load("retail_store.pos.blind_cash", "pos/blind_cash.py")
		self.assertTrue(blind.is_blind())
		migration.execute()
		self.assertEqual(self.writes, [("Retail Store Settings", "blind_cash_count", 1)])
		self.mode(False)
		migration.execute()
		self.assertFalse(blind.is_blind())

	def test_close_preview_filters_only_for_employees_when_enabled(self):
		for enabled in (True, False):
			for role in ("Sales Associate", "Sales Store Manager", "Store Manager", "System Manager"):
				with self.subTest(enabled=enabled, role=role):
					self.mode(enabled)
					self.roles = [role]
					r = self.cp["get_open_close_context"]("Till 1")
					self.assertEqual(r["helcim_reconciliation"], self.warnings)
					if enabled and role not in ("Store Manager", "System Manager"):
						self.assertTrue(r["blind_cash_count"])
						cash = r["modes"][0]
						for key in ("expected_amount", "difference", "counted_amount"):
							self.assertNotIn(key, cash)
						for key in ("expected_total", "expected_help", "cash_movements", "returns_total", "exchanges_total"):
							self.assertNotIn(key, r)
						self.assertEqual(r["modes"][1]["expected_amount"], 50)
					else:
						self.assertNotIn("blind_cash_count", r)
						self.assertEqual(r["modes"][0]["expected_amount"], 200)
						self.assertEqual(r["modes"][0]["difference"], -200)
						self.assertEqual(r["expected_total"], 250)
						self.assertEqual(r["cash_movements"], self.movements)
		self.assertEqual(self.preview[0]["expected_amount"], 200)

	def test_drawer_summary_filters_in_both_endpoints(self):
		for enabled in (True, False):
			for role in ("Sales Associate", "Store Manager", "System Manager"):
				with self.subTest(enabled=enabled, role=role):
					self.mode(enabled)
					self.roles = [role]
					web = self.tc["get_web_cash_management"]("OPEN-1")
					desk = self.tc["get_till_cash_context"]("OPEN-1")
					if enabled and role == "Sales Associate":
						self.assertEqual(web["summary"], {"opening_float": 100})
						self.assertTrue(web["blind_cash_count"])
						self.assertNotIn("net_movement", web)
						self.assertNotIn("net_movement", desk)
					else:
						self.assertEqual(web["summary"]["expected_cash"], 200)
						self.assertEqual(web["summary"]["cash_sales"], 118)
						self.assertEqual(web["net_movement"], 20)
						self.assertEqual(desk["net_movement"], 20)

	def test_mismatched_count_closes_stores_difference_and_notifies(self):
		close = self.configure_close()
		for enabled in (True, False):
			for counted in (198, 203):
				with self.subTest(enabled=enabled, counted=counted):
					self.mode(enabled)
					self.f.enqueue.reset_mock()
					result = close("OPEN-1", cash_amounts={"Cash": counted})
					row = self.closing.payment_reconciliation[0]
					self.assertEqual((row.expected_amount, row.closing_amount, row.difference),
						(200, counted, counted - 200))
					self.assertEqual(self.recorded[-1]["expected_amount"], 200)
					self.assertEqual(self.recorded[-1]["difference"], counted - 200)
					self.assertEqual(self.closing.docstatus, 1)
					self.assertEqual(self.closing.payment_reconciliation[1].closing_amount, 50)
					self.t.commit()
					self.f.enqueue.assert_called_once()
					self.assertTrue(self.t.s.send_discrepancy("CLOSE-1"))
					if enabled:
						self.assertTrue(result["blind_cash_count"])
						self.assertEqual(result["counted_cash"], counted)
						self.assertEqual(result["rows"][0], {
							"mode_of_payment": "Cash", "is_cash": True, "closing_amount": counted})
						self.assertNotIn("till_cash_net_movement", result)
						self.assertNotIn("grand_total", result)
					else:
						self.assertEqual(result["rows"][0]["expected_amount"], 200)
						self.assertEqual(result["rows"][0]["difference"], counted - 200)
		self.assertEqual(self.t.errors, [])

	def test_card_block_still_prevents_blind_close(self):
		close = self.configure_close()
		self.enforce.side_effect = self.f.ValidationError("Manager acknowledgement required")
		with self.assertRaises(self.f.ValidationError):
			close("OPEN-1", cash_amounts={"Cash": 198})
		self.assertEqual(self.events, [])

	def test_closing_slips_depend_on_setting_and_viewer(self):
		for saved in (True, False):
			self.t.saved = saved
			for enabled in (True, False):
				for role in ("Sales Associate", "Store Manager", "System Manager"):
					with self.subTest(saved=saved, enabled=enabled, role=role):
						self.mode(enabled)
						self.roles = [role]
						slip = self.t.s.get_slip("Till 1", "Closing", "CLOSE-1")
						if enabled and role == "Sales Associate":
							self.assertTrue(slip["blind_cash_count"])
							self.assertEqual(slip["counted"], 198)
							for key in ("expected", "difference", "difference_type", "cash_in", "cash_out"):
								self.assertNotIn(key, slip)
							self.assertTrue(slip["payments"])
							for p in slip["payments"]:
								self.assertEqual(set(p), {"mode_of_payment", "is_cash", "counted"})
							if saved:
								self.assertEqual(slip["denominations"][0]["count"], 5)
						else:
							self.assertEqual(slip["expected"], 200)
							self.assertEqual(slip["difference"], -2)
		self.t.saved = True
		self.mode(True)
		self.roles = ["Sales Associate"]
		opening = self.t.s.get_slip("Till 1", "Opening", "OPEN-1")
		self.assertEqual(opening["counted"], 100)
		self.assertNotIn("blind_cash_count", opening)
		self.f.session.user = "Administrator"
		self.assertEqual(self.t.s.get_slip("Till 1")["expected"], 200)

	@unittest.skipUnless(shutil.which("node"), "needs Node")
	def test_frontend_both_modes(self):
		result = subprocess.run(
			["node", str(base.ROOT / "tests" / "test_blind_cash.js")],
			capture_output=True, text=True, timeout=30,
		)
		self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
