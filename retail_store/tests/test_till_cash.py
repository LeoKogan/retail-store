"""Offline tests for POS till cash management (Cash In / Cash Out).

Run without a site:
    python3 -m unittest retail_store.tests.test_till_cash -v
"""

import importlib
import json
import os
import sys
import types
import unittest
from unittest import mock


class D(dict):
	def __getattr__(self, key):
		return self.get(key)

	def __setattr__(self, key, value):
		self[key] = value


APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def make_frappe():
	f = types.ModuleType("frappe")
	f._ = lambda s: s
	f._dict = D
	f.whitelist = lambda *a, **k: (lambda fn: fn)
	f.PermissionError = type("PermissionError", (Exception,), {})
	f.ValidationError = type("ValidationError", (Exception,), {})
	f.session = D(user="manager@example.com")
	f.local = D(flags=D())
	f.errors = []

	def throw(message, exc=None, **kwargs):
		raise (exc or f.ValidationError)(message)

	f.throw = throw
	f.log_error = lambda *a, **k: f.errors.append((a, k))
	f.get_roles = mock.Mock(return_value=["Store Manager"])
	f.get_installed_apps = mock.Mock(return_value=["frappe", "erpnext", "hrms", "retail_store"])
	f.get_cached_value = mock.Mock(return_value=None)
	f.get_all = mock.Mock(return_value=[])
	f.get_doc = mock.Mock()
	f.db = D(
		get_value=mock.Mock(return_value=None),
		exists=mock.Mock(return_value=None),
	)

	u = types.ModuleType("frappe.utils")
	u.cint = lambda v=0: int(v or 0)
	u.flt = lambda v=0, precision=None: (
		round(float(v or 0), precision) if precision is not None else float(v or 0)
	)
	u.today = lambda: "2026-12-29"
	u.nowtime = lambda: "14:30:00"
	u.escape_html = lambda s: str(s or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
	f.utils = u

	model_mod = types.ModuleType("frappe.model")
	doc_mod = types.ModuleType("frappe.model.document")

	class Document(D):
		def db_set(self, field, value):
			self[field] = value

	doc_mod.Document = Document
	model_mod.document = doc_mod
	return f, model_mod, doc_mod


class TillCashTest(unittest.TestCase):
	def setUp(self):
		self.f, self.model_mod, self.doc_mod = make_frappe()
		self.patcher = mock.patch.dict(
			sys.modules,
			{
				"frappe": self.f,
				"frappe.utils": self.f.utils,
				"frappe.model": self.model_mod,
				"frappe.model.document": self.doc_mod,
			},
		)
		self.patcher.start()
		self.modules = [
			"retail_store.pos.till_cash",
			"retail_store.retail_store.doctype.till_cash_movement.till_cash_movement",
			"retail_store.retail_store.report.till_cash_movements.till_cash_movements",
		]
		for m in self.modules:
			sys.modules.pop(m, None)
		self.tc = importlib.import_module("retail_store.pos.till_cash")

		# Default fixtures in mock DB
		self.opening = D(
			name="POS-OPE-2026-00001",
			company="CRAFTED",
			pos_profile="CFM West Till 1",
			docstatus=1,
			status="Open",
			balance_details=[D(mode_of_payment="Cash", opening_amount=200)],
		)
		self.reasons = {
			"Float top-up": D(direction="In", requires_note=0, enabled=1),
			"Bank deposit / remove to safe": D(direction="Out", requires_note=0, enabled=1),
			"Owner withdrawal": D(direction="Out", requires_note=0, enabled=1),
			"Petty cash expense": D(direction="Out", requires_note=0, enabled=1),
			"Change from bank": D(direction="In", requires_note=0, enabled=1),
			"Other (In)": D(direction="In", requires_note=1, enabled=1),
			"Other (Out)": D(direction="Out", requires_note=1, enabled=1),
		}
		self.default_contras = {
			("Bank deposit / remove to safe", "CRAFTED"): "Safe Cash - CGS",
			("Float top-up", "CRAFTED"): "Safe Cash - CGS",
			("Owner withdrawal", "CRAFTED"): "Owner Drawings - CGS",
		}
		self.accounts = {
			"Till Cash - CGS": D(company="CRAFTED", is_group=0),
			"Safe Cash - CGS": D(company="CRAFTED", is_group=0),
			"Owner Drawings - CGS": D(company="CRAFTED", is_group=0),
			"Petty Cash Expense - CGS": D(company="CRAFTED", is_group=0),
			"Cash Group - CGS": D(company="CRAFTED", is_group=1),
			"Other Co Account - OTH": D(company="Other Co", is_group=0),
		}
		self.created_jes = []

		def db_get_value(dt, filters, fieldname=None, as_dict=False):
			if dt == "POS Profile" and fieldname == "warehouse":
				return "CFM West - CGS"
			if dt == "Store Outlets" and isinstance(filters, dict) and filters.get("warehouse") == "CFM West - CGS":
				return "CFM West"
			if dt == "Till Cash Reason":
				return self.reasons.get(filters)
			if dt == "Mode of Payment" and fieldname == "type":
				return "Cash" if filters == "Cash" else "Bank"
			if dt == "Mode of Payment Account":
				if isinstance(filters, dict) and filters.get("parent") == "Cash" and filters.get("company") == "CRAFTED":
					return "Till Cash - CGS"
				return None
			if dt == "Till Cash Reason Account" and isinstance(filters, dict):
				return self.default_contras.get((filters.get("parent"), filters.get("company")))
			if dt == "Account":
				return self.accounts.get(filters)
			return None

		def get_cached_value(dt, name, fieldname):
			if dt == "Company" and name == "CRAFTED":
				return {"default_currency": "CAD", "cost_center": "Main - CGS", "default_cash_account": "Till Cash - CGS"}.get(
					fieldname
				)
			return None

		def get_all(dt, filters=None, fields=None, order_by=None):
			if dt == "POS Payment Method":
				return [D(mode_of_payment="Cash", default=1), D(mode_of_payment="Card", default=0)]
			return []

		def get_doc(arg1, arg2=None):
			if isinstance(arg1, dict):
				if arg1.get("doctype") == "Journal Entry":
					je = D(arg1)
					je.name = f"ACC-JV-2026-{len(self.created_jes) + 1:05d}"
					je.flags = D()
					je.docstatus = 0
					je.insert = lambda: self.created_jes.append(je)
					je.submit = lambda: setattr(je, "docstatus", 1)
					je.cancel = lambda: setattr(je, "docstatus", 2)
					return je
				return D(arg1)
			if arg1 == "POS Opening Entry" and arg2 == self.opening.name:
				return self.opening
			if arg1 == "Journal Entry":
				for je in self.created_jes:
					if je.name == arg2:
						return je
			raise KeyError(f"Unknown doc: {arg1} {arg2}")

		self.f.db.get_value = db_get_value
		self.f.get_cached_value = get_cached_value
		self.f.get_all = get_all
		self.f.get_doc = get_doc

	def tearDown(self):
		for m in self.modules:
			sys.modules.pop(m, None)
		self.patcher.stop()

	def _movement(self, **overrides):
		base = D(
			name="TCM-2026-00001",
			company="CRAFTED",
			pos_profile="CFM West Till 1",
			pos_opening_entry=self.opening.name,
			direction="Out",
			amount=100,
			reason="Bank deposit / remove to safe",
			note="",
			contra_account=None,
			posted_by=None,
			posting_date=None,
			posting_time=None,
		)
		base.update(overrides)
		return base

	# --- Role checks ---

	def test_role_check_allows_till_staff_and_admin(self):
		for role in ("Store Manager", "Sales Store Manager", "System Manager", "Sales Associate", "Store Associate"):
			self.f.session.user = "user@example.com"
			self.f.get_roles = mock.Mock(return_value=[role])
			self.assertTrue(self.tc.can_manage_till_cash())
			self.tc.check_manager_role()

		self.f.session.user = "Administrator"
		self.f.get_roles = mock.Mock(return_value=[])
		self.assertTrue(self.tc.can_manage_till_cash())

	def test_role_check_blocks_everyone_else(self):
		self.f.session.user = "consignor@example.com"
		for roles in (["Consignor"], ["Employee"], ["Accounts User"], []):
			self.f.get_roles = mock.Mock(return_value=roles)
			self.assertFalse(self.tc.can_manage_till_cash())
			with self.assertRaises(self.f.PermissionError):
				self.tc.validate_movement(self._movement())
			with self.assertRaises(self.f.PermissionError):
				self.tc.get_till_cash_context(self.opening.name)

	# --- Note required for Other ---

	def test_note_required_for_other_in_and_out(self):
		for direction, reason in (("In", "Other (In)"), ("Out", "Other (Out)")):
			doc = self._movement(direction=direction, reason=reason, note="   ", contra_account="Safe Cash - CGS")
			with self.assertRaises(self.f.ValidationError) as ctx:
				self.tc.validate_movement(doc)
			self.assertIn("note", str(ctx.exception).lower())

			doc.note = "Emergency coin roll swap"
			self.tc.validate_movement(doc)

	def test_reason_direction_mismatch_blocked(self):
		doc = self._movement(direction="In", reason="Owner withdrawal")
		with self.assertRaises(self.f.ValidationError):
			self.tc.validate_movement(doc)

	# --- Open register check ---

	def test_blocked_without_open_register(self):
		with self.assertRaises(self.f.ValidationError):
			self.tc.validate_movement(self._movement(pos_opening_entry=""))

		self.opening.status = "Closed"
		with self.assertRaises(self.f.ValidationError):
			self.tc.validate_movement(self._movement())

		self.opening.status = "Open"
		self.opening.docstatus = 0
		with self.assertRaises(self.f.ValidationError):
			self.tc.validate_movement(self._movement())

	# --- Contra account checks ---

	def test_blocked_without_contra_account_on_submit(self):
		# Petty cash expense has no default contra account configured
		doc = self._movement(direction="Out", reason="Petty cash expense", amount=25, note="Office supplies")
		self.tc.validate_movement(doc)
		self.assertIsNone(doc.contra_account)
		with self.assertRaises(self.f.ValidationError) as ctx:
			self.tc.validate_movement_for_submit(doc)
		self.assertIn("till cash reason", str(ctx.exception).lower())

	def test_contra_account_override_and_validation(self):
		doc = self._movement(
			direction="Out",
			reason="Petty cash expense",
			note="Office supplies",
			amount=25,
			contra_account="Petty Cash Expense - CGS",
		)
		self.tc.validate_movement(doc)
		self.tc.validate_movement_for_submit(doc)
		self.assertEqual(doc.contra_account, "Petty Cash Expense - CGS")

		# Group account blocked
		with self.assertRaises(self.f.ValidationError):
			self.tc.validate_movement(self._movement(contra_account="Cash Group - CGS"))

		# Wrong company blocked
		with self.assertRaises(self.f.ValidationError):
			self.tc.validate_movement(self._movement(contra_account="Other Co Account - OTH"))

		# Same as cash account blocked
		with self.assertRaises(self.f.ValidationError):
			self.tc.validate_movement(self._movement(contra_account="Till Cash - CGS"))

	# --- Journal Entry creation & cancel ---

	def test_je_direction_for_cash_out_and_cash_in(self):
		# Cash Out: debit contra, credit cash_account
		out_doc = self._movement(
			name="TCM-2026-00001",
			direction="Out",
			amount=150,
			reason="Bank deposit / remove to safe",
			note="Midday drop",
		)
		self.tc.validate_movement(out_doc)
		self.tc.validate_movement_for_submit(out_doc)
		je_out_name = self.tc.create_journal_entry(out_doc)
		je_out = self.created_jes[0]
		self.assertEqual(je_out_name, je_out.name)
		self.assertEqual(je_out.voucher_type, "Cash Entry")
		self.assertEqual(je_out.docstatus, 1)
		self.assertEqual(je_out.accounts[0]["account"], "Safe Cash - CGS")
		self.assertEqual(je_out.accounts[0]["debit_in_account_currency"], 150.0)
		self.assertEqual(je_out.accounts[1]["account"], "Till Cash - CGS")
		self.assertEqual(je_out.accounts[1]["credit_in_account_currency"], 150.0)
		self.assertIn("Bank deposit / remove to safe", je_out.user_remark)
		self.assertIn("Midday drop", je_out.user_remark)
		self.assertIn("CFM West Till 1", je_out.user_remark)
		self.assertIn("manager@example.com", je_out.user_remark)

		# Cash In: debit cash_account, credit contra
		in_doc = self._movement(
			name="TCM-2026-00002",
			direction="In",
			amount=75,
			reason="Float top-up",
			note="Added $5 bills",
		)
		self.tc.validate_movement(in_doc)
		self.tc.validate_movement_for_submit(in_doc)
		self.tc.create_journal_entry(in_doc)
		je_in = self.created_jes[1]
		self.assertEqual(je_in.voucher_type, "Cash Entry")
		self.assertEqual(je_in.docstatus, 1)
		self.assertEqual(je_in.accounts[0]["account"], "Till Cash - CGS")
		self.assertEqual(je_in.accounts[0]["debit_in_account_currency"], 75.0)
		self.assertEqual(je_in.accounts[1]["account"], "Safe Cash - CGS")
		self.assertEqual(je_in.accounts[1]["credit_in_account_currency"], 75.0)

	def test_cancel_cancels_journal_entry(self):
		doc = self._movement(direction="Out", amount=50, reason="Owner withdrawal")
		self.tc.validate_movement(doc)
		doc.journal_entry = self.tc.create_journal_entry(doc)
		je = self.created_jes[0]
		self.assertEqual(je.docstatus, 1)

		self.tc.cancel_journal_entry(doc)
		self.assertEqual(je.docstatus, 2)

		# Cancelling again when already cancelled is a no-op
		self.tc.cancel_journal_entry(doc)
		self.assertEqual(je.docstatus, 2)

	# --- POS Closing Entry adjustment ---

	def test_closing_expected_cash_adjusted_by_net_movements_and_idempotent(self):
		movements = [
			D(name="TCM-2026-00001", direction="In", amount=100, reason="Float top-up", note="", posted_by="mgr@example.com", mode_of_payment="Cash"),
			D(name="TCM-2026-00002", direction="Out", amount=160, reason="Bank deposit / remove to safe", note="Safe drop", posted_by="mgr@example.com", mode_of_payment="Cash"),
		]
		# Net movement = +100 - 160 = -60
		with mock.patch.object(self.tc, "get_submitted_movements", return_value=movements):
			closing = D(
				pos_opening_entry=self.opening.name,
				pos_profile="CFM West Till 1",
				company="CRAFTED",
				payment_reconciliation=[
					D(mode_of_payment="Cash", opening_amount=200, expected_amount=350, closing_amount=290, difference=-60),
					D(mode_of_payment="Card", opening_amount=0, expected_amount=500, closing_amount=500, difference=0),
				],
			)
			comments = []
			closing.add_comment = lambda kind, text: comments.append((kind, text))

			self.tc.adjust_pos_closing_entry(closing)
			cash_row = closing.payment_reconciliation[0]
			card_row = closing.payment_reconciliation[1]
			self.assertEqual(cash_row.expected_amount, 290.0)
			self.assertEqual(cash_row.difference, 0.0)
			self.assertEqual(card_row.expected_amount, 500)
			self.assertEqual(closing.till_cash_net_movement, -60.0)
			self.assertIn("TCM-2026-00001", closing.till_cash_movements_summary)
			self.assertIn("TCM-2026-00002", closing.till_cash_movements_summary)

			# Saving the draft again must NOT apply -60 a second time
			self.tc.adjust_pos_closing_entry(closing)
			self.assertEqual(cash_row.expected_amount, 290.0)
			self.assertEqual(cash_row.difference, 0.0)

			# on_submit adds a timeline comment
			self.tc.add_closing_movements_comment(closing)
			self.assertEqual(len(comments), 1)
			self.assertIn("TCM-2026-00002", comments[0][1])

	# --- Report ---

	def test_report_returns_signed_amounts_and_columns(self):
		rep = importlib.import_module(
			"retail_store.retail_store.report.till_cash_movements.till_cash_movements"
		)
		self.f.get_all = mock.Mock(
			return_value=[
				D(name="TCM-2026-00001", company="CRAFTED", direction="In", amount=100),
				D(name="TCM-2026-00002", company="CRAFTED", direction="Out", amount=40),
			]
		)
		columns, rows = rep.execute({"from_date": "2026-12-01", "to_date": "2026-12-31", "pos_profile": "CFM West Till 1"})
		self.assertTrue(any(c["fieldname"] == "signed_amount" for c in columns))
		self.assertEqual(rows[0].signed_amount, 100.0)
		self.assertEqual(rows[1].signed_amount, -40.0)

	# --- Fixture & schema guards ---

	def test_fixtures_and_schema_have_no_account_numbers_and_all_reasons(self):
		with open(os.path.join(APP, "seed_data", "till_cash_reason.json"), encoding="utf-8") as fh:
			reasons = json.load(fh)
		by_name = {r["reason_name"]: r for r in reasons}
		expected = {
			"Float top-up": ("In", 0),
			"Bank deposit": ("Out", 0),
			"Remove to safe": ("Out", 0),
			"Owner withdrawal": ("Out", 0),
			"Petty cash expense": ("Out", 0),
			"Change from bank": ("In", 0),
			"Other (In)": ("In", 1),
			"Other (Out)": ("Out", 1),
		}
		self.assertEqual(set(by_name.keys()), set(expected.keys()))
		for name, (direction, req_note) in expected.items():
			self.assertEqual(by_name[name]["direction"], direction)
			self.assertEqual(by_name[name]["requires_note"], req_note)
			self.assertNotIn("default_accounts", by_name[name])

		with open(
			os.path.join(APP, "retail_store", "doctype", "till_cash_movement", "till_cash_movement.json"),
			encoding="utf-8",
		) as fh:
			schema = json.load(fh)
		self.assertEqual(schema["autoname"], "TCM-.YYYY.-.#####")
		self.assertEqual(schema["is_submittable"], 1)



	def test_amount_must_be_positive(self):
		for bad in (0, -10, None):
			with self.assertRaises(self.f.ValidationError):
				self.tc.validate_movement(self._movement(amount=bad))

	def test_no_previous_till_brand_in_new_files(self):
		new_files = [
			"pos/till_cash.py",
			"public/js/pos_till_cash.js",
			"seed_data/till_cash_reason.json",
			"retail_store/doctype/till_cash_movement/till_cash_movement.py",
			"retail_store/doctype/till_cash_movement/till_cash_movement.json",
			"retail_store/doctype/till_cash_reason/till_cash_reason.py",
			"retail_store/doctype/till_cash_reason/till_cash_reason.json",
			"retail_store/doctype/till_cash_reason_account/till_cash_reason_account.py",
			"retail_store/doctype/till_cash_reason_account/till_cash_reason_account.json",
			"retail_store/report/till_cash_movements/till_cash_movements.py",
			"retail_store/report/till_cash_movements/till_cash_movements.js",
			"retail_store/report/till_cash_movements/till_cash_movements.json",
		]
		for rel in new_files:
			text = open(os.path.join(APP, rel), encoding="utf-8").read().lower()
			self.assertNotIn("light" + "speed", text, rel)
			self.assertNotIn("ven" + "d_", text, rel)


if __name__ == "__main__":
	unittest.main()
