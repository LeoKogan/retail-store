"""Till cash account setup, fallbacks, and receipt validation."""

import base64
import importlib
import os
import sys
import types
import unittest
from unittest import mock

from retail_store.tests import test_till_cash as base

D = base.D


class TestTillCashAccounts(unittest.TestCase):
	def setUp(self):
		self.base = base.TillCashTest("runTest")
		self.base.setUp()
		self.addCleanup(self.base.tearDown)
		self.f = self.base.f
		self.tc = self.base.tc

	def test_only_other_reasons_automatically_use_company_fallback(self):
		tc = self.tc
		with mock.patch.object(tc, "get_fallback_contra_account", side_effect=lambda company: {
			"CRAFTED": "Safe Cash - CGS", "Other Co": "Other Co Account - OTH"
		}.get(company)):
			self.assertEqual(tc.resolve_contra_account("Owner withdrawal", "CRAFTED"), "Owner Drawings - CGS")
			self.assertIsNone(tc.resolve_contra_account("Change from bank", "CRAFTED"))
			doc = self.base._movement(direction="In", reason="Change from bank")
			tc.validate_movement(doc)
			self.assertIsNone(doc.contra_account)
			with self.assertRaisesRegex(self.f.ValidationError, "Till Cash Reason"):
				tc.validate_movement_for_submit(doc)
			for reason in ("Other (In)", "Other (Out)"):
				self.assertEqual(tc.resolve_contra_account(reason, "CRAFTED"), "Safe Cash - CGS")
			self.assertEqual(tc.resolve_contra_account("Other (In)", "Other Co"), "Other Co Account - OTH")

	def test_unmapped_reason_requires_explicit_choice_despite_suspense_fallback(self):
		docs = self.record_setup("Store Manager")
		self.h_accounts = self.base.accounts
		self.h_accounts["Cash Suspense - CGS"] = D(company="CRAFTED", is_group=0)
		with mock.patch.object(self.tc, "get_fallback_contra_account", return_value="Cash Suspense - CGS"):
			with self.assertRaisesRegex(self.f.ValidationError, "Nothing was recorded"):
				self.record()
			self.assertEqual(docs, [])
			other = self.record(direction="Out", reason="Other (Out)", note="Miscellaneous")
			self.assertEqual(other["contra_account"], "Cash Suspense - CGS")
			chosen = self.record(contra_account="Safe Cash - CGS")
			self.assertEqual(chosen["contra_account"], "Safe Cash - CGS")

			self.f.get_roles.return_value = ["Sales Associate"]
			with self.assertRaisesRegex(self.f.ValidationError, "Nothing was recorded"):
				self.record(contra_account="Cash Suspense - CGS")

	def test_fallback_reads_only_the_requested_company(self):
		self.f.db.exists = mock.Mock(return_value=True)
		self.f.db.get_value = mock.Mock(return_value="Cash Suspense - CGS")
		self.assertEqual(self.tc.get_fallback_contra_account("CRAFTED"), "Cash Suspense - CGS")
		self.f.db.get_value.assert_called_once_with(
			"Till Cash Fallback Account",
			{"parent": "Retail Store Settings", "parenttype": "Retail Store Settings", "company": "CRAFTED"},
			"contra_account",
		)

	def test_petty_cash_requires_note_or_receipt(self):
		tc = self.tc
		for note in ("", "   "):
			with self.assertRaisesRegex(self.f.ValidationError, "note or attach a receipt"):
				tc.validate_movement(self.base._movement(reason="Petty cash expense", note=note))
		for values in (
			{"note": "Cleaning supplies"},
			{"receipt_attachment": "/private/files/receipt.pdf"},
			{"flags": D(pending_receipt=True)},
		):
			tc.validate_movement(self.base._movement(reason="Petty cash expense", **values))

	def test_receipt_upload_validation(self):
		pdf = b"%PDF-1.4 test"
		self.assertEqual(
			self.tc.decode_receipt("receipt.pdf", base64.b64encode(pdf).decode()),
			("receipt.pdf", pdf),
		)
		for name, content in (
			("receipt.exe", base64.b64encode(pdf).decode()),
			("receipt.pdf", "not base64!"),
			("receipt.pdf", base64.b64encode(b"wrong content").decode()),
			("receipt.pdf", base64.b64encode(b"").decode()),
			("receipt.pdf", base64.b64encode(b"%PDF" + b"0" * (5 * 1024 * 1024)).decode()),
		):
			with self.subTest(name=name), self.assertRaises(self.f.ValidationError):
				self.tc.decode_receipt(name, content)

	def record_setup(self, role="Store Manager"):
		f, tc = self.f, self.tc
		self.base.opening.user = f.session.user
		f.get_roles = mock.Mock(return_value=[role])
		f.has_permission = mock.Mock(return_value=False)
		docs = []

		def get_doc(values):
			doc = D(values)
			doc.flags = D()
			if doc.doctype == "Till Cash Movement":
				doc.name = "TCM-1"
			else:
				doc.name = "ACC-JV-1"
			doc.insert = lambda: tc.validate_movement(doc) if doc.doctype == "Till Cash Movement" else None

			def submit():
				if doc.doctype == "Journal Entry":
					return
				tc.validate_movement_for_submit(doc)
				doc.journal_entry = tc.create_journal_entry(doc)

			doc.submit = submit
			doc.db_set = lambda key, value: doc.__setitem__(key, value)
			docs.append(doc)
			return doc

		f.get_doc = get_doc
		p = mock.patch.object(tc, "get_open_pos_opening_entry", return_value=self.base.opening)
		p.start()
		self.addCleanup(p.stop)
		return docs

	def record(self, **kwargs):
		args = dict(
			pos_opening_entry=self.base.opening.name,
			direction="In",
			amount=5,
			reason="Change from bank",
		)
		args.update(kwargs)
		return self.tc.record_till_cash_movement(**args)

	def test_missing_account_explains_where_to_configure_it(self):
		docs = self.record_setup()
		with self.assertRaises(self.f.ValidationError) as ctx:
			self.record()
		self.assertIn("choose an account", str(ctx.exception))
		self.assertIn("Till Cash Reason", str(ctx.exception))
		self.assertEqual(docs, [])

	def test_managers_can_choose_an_inline_account_but_cashiers_cannot(self):
		self.record_setup("Store Manager")
		result = self.record(contra_account="Safe Cash - CGS")
		self.assertEqual(result["contra_account"], "Safe Cash - CGS")

		self.f.get_roles.return_value = ["System Manager"]
		self.assertEqual(self.record(contra_account="Safe Cash - CGS")["contra_account"], "Safe Cash - CGS")

		self.f.get_roles.return_value = ["Sales Associate"]
		with self.assertRaisesRegex(self.f.ValidationError, "Till Cash Reason"):
			self.record(contra_account="Safe Cash - CGS")
		result = self.record(reason="Float top-up", contra_account="Owner Drawings - CGS")
		self.assertEqual(result["contra_account"], "Safe Cash - CGS")

	def test_uploaded_receipt_is_saved_privately_on_movement(self):
		self.record_setup()
		self.base.default_contras[("Petty cash expense", "CRAFTED")] = "Petty Cash Expense - CGS"
		module = types.ModuleType("frappe.utils.file_manager")
		module.save_file = mock.Mock(return_value=D(file_url="/private/files/receipt.pdf"))
		with mock.patch.dict(sys.modules, {"frappe.utils.file_manager": module}):
			result = self.record(
				direction="Out", reason="Petty cash expense",
				receipt_filename="receipt.pdf",
				receipt_content=base64.b64encode(b"%PDF-1.4 test").decode(),
			)
		self.assertEqual(result["receipt_attachment"], "/private/files/receipt.pdf")
		self.assertEqual(module.save_file.call_args.kwargs["is_private"], 1)
		self.assertEqual(module.save_file.call_args.args[2:4], ("Till Cash Movement", "TCM-1"))


class TestTillCashAccountSetup(unittest.TestCase):
	def setUp(self):
		self.base = base.TillCashTest("runTest")
		self.base.setUp()
		self.addCleanup(self.base.tearDown)
		import retail_store
		prior = sys.modules.pop("retail_store.till_cash_setup", None)
		attr = getattr(retail_store, "till_cash_setup", None)

		def restore():
			sys.modules.pop("retail_store.till_cash_setup", None)
			if prior is not None:
				sys.modules["retail_store.till_cash_setup"] = prior
			if attr is not None:
				retail_store.till_cash_setup = attr
			elif hasattr(retail_store, "till_cash_setup"):
				delattr(retail_store, "till_cash_setup")

		self.addCleanup(restore)
		self.setup = importlib.import_module("retail_store.till_cash_setup")
		self.f = f = self.base.f
		self.accounts = []
		self.docs = {}
		self.comments = []
		self.companies = {"CRAFTED": "CGS", "Second": "SEC"}
		for company, abbr in self.companies.items():
			for name, root, parent in (
				("Assets", "Asset", ""),
				("Current Assets", "Asset", "Assets"),
				("Liabilities", "Liability", ""),
				("Current Liabilities", "Liability", "Liabilities"),
			):
				self.accounts.append(D(
					name=f"{name} - {abbr}", account_name=name, company=company,
					root_type=root, account_type="", is_group=1, disabled=0,
					parent_account=parent,
				))

		for name in [*self.base.reasons, "Bank deposit", "Remove to safe"]:
			self.make_doc(D(doctype="Till Cash Reason", name=name, default_accounts=[], enabled=1))
		settings = self.make_doc(D(
			doctype="Retail Store Settings", name="Retail Store Settings",
			default_till_cash_contra_accounts=[],
		))

		def exists(dt, name=None):
			if dt == "DocType":
				return True
			if dt == "Company":
				return name in self.companies
			if dt == "Account":
				return any(a.company == name["company"] and a.is_group for a in self.accounts)
			return (dt, name) in self.docs

		def get_value(dt, name, field=None, **kw):
			if dt == "Company":
				return self.companies.get(name)
			fields = {
				"Till Cash Reason Account": ("Till Cash Reason", "default_accounts"),
				"Till Cash Fallback Account": ("Retail Store Settings", "default_till_cash_contra_accounts"),
			}
			if dt in fields:
				parent, table = fields[dt]
				doc = self.docs.get((parent, name["parent"]))
				for row in doc.get(table, []) if doc else []:
					if row.company == name["company"]:
						return row.get("contra_account")
			return None

		def matches(row, filters):
			return all(row.get(k) == v for k, v in (filters or {}).items())

		def get_all(dt, filters=None, **kw):
			self.assertEqual(dt, "Account")
			return [D(a) for a in self.accounts if matches(a, filters)]

		def get_doc(dt, name=None):
			if isinstance(dt, dict):
				data = D(dt)
				if data.doctype == "Account":
					data.name = f"{data.account_name} - {self.companies[data.company]}"

				def insert(**kw):
					self.make_doc(data)
					if data.doctype == "Account":
						self.accounts.append(D(data))
					return data

				data.insert = insert
				return data
			return self.docs[(dt, name or dt)]

		f.db.exists = exists
		f.db.get_value = get_value
		f.db.set_value = lambda dt, name, field, value: self.docs[(dt, name)].__setitem__(field, value)
		f.get_all = get_all
		f.get_doc = get_doc
		f.get_app_path = lambda app, *parts: os.path.join(base.APP, *parts)

	def make_doc(self, doc):
		doc.flags = D()

		def append(field, values):
			doc.setdefault(field, []).append(D(values))

		doc.append = append
		doc.save = lambda **kw: doc
		doc.add_comment = lambda kind, text: self.comments.append((doc.name, text))
		self.docs[(doc.doctype, doc.name)] = doc
		return doc

	def mapping(self, reason, company="CRAFTED"):
		doc = self.docs[("Till Cash Reason", reason)]
		return next((r.contra_account for r in doc.default_accounts if r.company == company), None)

	def test_creates_approved_accounts_and_is_idempotent(self):
		result = self.setup.setup_company_till_cash("CRAFTED")
		self.assertEqual(len(result["created_accounts"]), 5)
		self.assertEqual(len(self.comments), 5)
		expected = {
			"Bank deposit": "Cash In Transit - CGS",
			"Remove to safe": "Cash in Safe - CGS",
			"Float top-up": "Cash in Safe - CGS",
			"Change from bank": "Cash In Transit - CGS",
			"Petty cash expense": "Petty Cash Clearing - CGS",
			"Owner withdrawal": "Shareholder Loan - CGS",
			"Other (In)": "Cash Suspense - CGS",
			"Other (Out)": "Cash Suspense - CGS",
		}
		self.assertEqual({name: self.mapping(name) for name in expected}, expected)
		accounts = {a.account_name: a for a in self.accounts if not a.is_group}
		self.assertEqual(accounts["Petty Cash Clearing"].parent_account, "Current Assets - CGS")
		self.assertEqual(accounts["Shareholder Loan"].root_type, "Liability")
		self.assertEqual(accounts["Cash in Safe"].account_type, "Cash")
		settings = self.docs[("Retail Store Settings", "Retail Store Settings")]
		self.assertEqual(settings.default_till_cash_contra_accounts[0].contra_account, "Cash Suspense - CGS")
		self.assertFalse(any(a.account_name == "Petty Cash Clearing" and a.company == "Second" for a in self.accounts))

		again = self.setup.setup_company_till_cash("CRAFTED")
		self.assertEqual(again, {"created_accounts": [], "mapped_reasons": [], "missing": []})
		self.assertEqual(len(self.comments), 5)
		self.setup.setup_company_till_cash("Second")
		self.assertEqual(self.mapping("Bank deposit", "Second"), "Cash In Transit - SEC")
		self.assertEqual(len(settings.default_till_cash_contra_accounts), 2)

	def test_preserves_existing_mappings_and_accounts(self):
		self.docs[("Till Cash Reason", "Float top-up")].default_accounts.append(
			D(company="CRAFTED", contra_account="Custom - CGS")
		)
		settings = self.docs[("Retail Store Settings", "Retail Store Settings")]
		settings.default_till_cash_contra_accounts.append(D(company="CRAFTED", contra_account="Custom - CGS"))
		self.accounts.append(D(
			name="Safe - CGS", account_name="Safe", company="CRAFTED", root_type="Asset",
			account_type="Cash", is_group=0, disabled=0,
		))
		self.setup.setup_company_till_cash("CRAFTED")
		self.assertEqual(self.mapping("Float top-up"), "Custom - CGS")
		self.assertEqual(self.mapping("Remove to safe"), "Safe - CGS")
		self.assertEqual(settings.default_till_cash_contra_accounts[0].contra_account, "Custom - CGS")

	def test_split_keeps_legacy_reason_disabled_for_history(self):
		del self.docs[("Till Cash Reason", "Bank deposit")]
		del self.docs[("Till Cash Reason", "Remove to safe")]
		self.setup.ensure_split_reasons()
		legacy = self.docs[("Till Cash Reason", "Bank deposit / remove to safe")]
		self.assertEqual(legacy.enabled, 0)
		for name in ("Bank deposit", "Remove to safe"):
			doc = self.docs[("Till Cash Reason", name)]
			self.assertEqual((doc.direction, doc.enabled), ("Out", 1))

	def test_only_managers_can_run_account_setup(self):
		self.f.get_roles.return_value = ["Sales Associate"]
		with self.assertRaises(self.f.PermissionError):
			self.setup.fill_till_cash_accounts("CRAFTED")


class TestCashWording(unittest.TestCase):
	def test_cash_screen_uses_cash_in_and_cash_out(self):
		with open(os.path.join(base.APP, "public", "js", "web_register.js"), encoding="utf-8") as fh:
			script = fh.read()
		start = script.index("async function loadCash()")
		end = script.index("function val(sel)", start)
		cash = script[start:end]
		import re
		self.assertIsNone(re.search(r"\bpay[ -](?:in|out)s?\b", cash, re.I))
		for label in (
			'line("Cash in",', 'line("Cash out",',
			'"Cash in" : "Cash out"',
			'Choose a reason for this ',
		):
			self.assertIn(label, cash)
