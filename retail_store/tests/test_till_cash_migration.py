"""Fixture synchronization must not erase site-specific till cash accounts."""

import copy
import importlib
import json
import sys
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from retail_store.tests import test_till_cash_accounts as accounts

APP = Path(__file__).resolve().parent.parent
D = accounts.D


class TestTillCashMigration(unittest.TestCase):
	def setUp(self):
		self.h = accounts.TestTillCashAccountSetup("runTest")
		self.h.setUp()
		self.addCleanup(self.h.doCleanups)

		# Load the real migration entry point against the same fake database.
		import retail_store
		names = [
			"retail_store.install",
			"retail_store.employee",
			"retail_store.pos.permissions",
		]
		patcher = mock.patch.dict(sys.modules)
		patcher.start()
		self.saved_attrs = dict(vars(retail_store))
		self.addCleanup(self.restore, patcher, retail_store)

		for name, attr in (
			("retail_store.employee", "grant_pay_rights"),
			("retail_store.pos.permissions", "grant_till_rights"),
		):
			module = types.ModuleType(name)
			setattr(module, attr, mock.Mock())
			sys.modules[name] = module
		# The External POS ID-link setup has its own tests (test_external_pos_id_link.py).
		id_link = types.ModuleType("retail_store.external_pos_id_link")
		id_link.setup_id_link_fields = mock.Mock()
		sys.modules["retail_store.external_pos_id_link"] = id_link
		sys.modules.pop("retail_store.install", None)
		self.install = importlib.import_module("retail_store.install")

		controller_module = "retail_store.retail_store.doctype.till_cash_reason.till_cash_reason"
		sys.modules.pop(controller_module, None)
		self.controller = importlib.import_module(controller_module).TillCashReason

		f = self.h.f
		f.db.savepoint = mock.Mock()
		f.db.rollback = mock.Mock()
		get_all = f.get_all
		f.get_all = lambda dt, **kw: list(self.h.companies) if dt == "Company" else get_all(dt, **kw)

	def restore(self, patcher, retail_store):
		patcher.stop()
		for name, value in self.saved_attrs.items():
			setattr(retail_store, name, value)

	def sync_fixtures(self):
		"""Reproduce Frappe's fixture import: replace existing documents with fixture data."""
		for path in sorted((APP / "fixtures").glob("*.json")):
			content = json.loads(path.read_text())
			for row in content if isinstance(content, list) else [content]:
				if row.get("doctype") == "Till Cash Reason":
					self.import_reason(row)

	def import_reason(self, row):
		h = self.h
		data = copy.deepcopy(row)
		doc = self.controller(data)
		doc.flags = D()

		def set_value(field, value):
			doc[field] = value

		def append(field, value):
			doc.setdefault(field, []).append(D(value))

		doc.set = set_value
		doc.append = append
		doc.save = lambda **kw: doc
		doc.before_import()
		h.docs[("Till Cash Reason", row["name"])] = doc

	def after_migrate(self):
		i = self.install
		with mock.patch.object(i, "ensure_roles"), \
			mock.patch.object(i, "ensure_scheduled_jobs"), \
			mock.patch("retail_store.patches.v0_6.allow_till_discounts_by_role.default_new_pos_profiles_to_allow_discounts"), \
			mock.patch("retail_store.patches.v0_7.setup_web_pos.execute"), \
			mock.patch("retail_store.patches.v0_7.seed_discount_limits_by_role.execute"), \
			mock.patch("retail_store.patches.v0_8.seed_report_settings_defaults.execute"), \
			mock.patch.object(sys.modules["retail_store.pos.permissions"], "hide_desk_pos_tiles", create=True), \
			mock.patch.dict(sys.modules, {"retail_store.pos.exchange": SimpleNamespace(ensure_exchange_clearing=lambda c: None)}), \
			mock.patch.object(importlib.import_module("retail_store.pos"), "exchange", SimpleNamespace(ensure_exchange_clearing=lambda c: None), create=True):
			i.after_migrate()

	def snapshot(self):
		return {
			(reason, company): self.h.mapping(reason, company)
			for reason in self.h.setup.REASON_ACCOUNTS
			for company in self.h.companies
		}

	def test_fixture_sync_then_after_migrate_preserves_mappings(self):
		h = self.h
		h.setup.setup_all_till_cash()
		h.docs[("Till Cash Reason", "Float top-up")].default_accounts[0].contra_account = "Custom Safe - CGS"
		h.docs[("Till Cash Reason", "Owner withdrawal")].enabled = 0
		before = self.snapshot()
		self.assertTrue(all(before.values()))

		self.sync_fixtures()
		self.assertEqual(self.snapshot(), before)
		self.after_migrate()

		self.assertEqual(self.snapshot(), before)
		self.assertEqual(self.h.f.errors, [])
		self.assertEqual(h.docs[("Till Cash Reason", "Owner withdrawal")].enabled, 0)
		self.after_migrate()
		self.assertEqual(self.snapshot(), before)

	def test_after_migrate_repairs_mappings_erased_by_previous_fixture_sync(self):
		h = self.h
		h.setup.setup_all_till_cash()
		expected = self.snapshot()
		custom = D(company="Second", contra_account="My Custom Account - SEC")
		for (dt, name), doc in h.docs.items():
			if dt == "Till Cash Reason" and name in h.setup.REASON_ACCOUNTS:
				doc.default_accounts = []
		h.docs[("Till Cash Reason", "Float top-up")].default_accounts = [custom]
		expected[("Float top-up", "Second")] = custom.contra_account

		self.sync_fixtures()
		self.after_migrate()

		self.assertEqual(self.snapshot(), expected)
		self.assertEqual(h.f.errors, [])

	def test_reintroduced_fixture_cannot_overwrite_existing_mappings(self):
		h = self.h
		h.setup.setup_all_till_cash()
		h.docs[("Till Cash Reason", "Bank deposit")].default_accounts[0].contra_account = "Custom Bank - CGS"
		before = h.mapping("Bank deposit")
		self.import_reason({
			"doctype": "Till Cash Reason", "name": "Bank deposit",
			"reason_name": "Bank deposit", "direction": "Out", "enabled": 1,
			"default_accounts": [],
		})
		self.assertEqual(h.mapping("Bank deposit"), before)

	def test_exported_seeds_do_not_contain_account_mappings(self):
		seeds = json.loads((APP / "seed_data/till_cash_reason.json").read_text())
		self.assertEqual(len(seeds), 8)
		for row in seeds:
			self.assertNotIn("default_accounts", row)
		for path in (APP / "fixtures").glob("*.json"):
			content = json.loads(path.read_text())
			for row in content if isinstance(content, list) else [content]:
				self.assertNotEqual(row.get("doctype"), "Till Cash Reason", path.name)


class TestReceiptLabels(unittest.TestCase):
	def setUp(self):
		p = mock.patch.dict(sys.modules)
		p.start()
		self.addCleanup(p.stop)
		from retail_store.tests.test_till_cash import make_frappe
		f, _, _ = make_frappe()
		f.utils.get_datetime = lambda value: value
		sys.modules["frappe"] = f
		sys.modules["frappe.utils"] = f.utils
		sys.modules.pop("retail_store.pos.receipt", None)
		import retail_store.pos as pos
		original = getattr(pos, "receipt", None)

		def restore():
			if original is not None:
				pos.receipt = original
		self.addCleanup(restore)
		self.receipt = importlib.import_module("retail_store.pos.receipt")

	def test_tax_rate_is_shown_once(self):
		cases = [
			("GST @ 5.0", 5.0, "GST 5%"),
			("GST 5%", 5, "GST 5%"),
			("GST (5%)", 5, "GST 5%"),
			("GST", 5.0, "GST 5%"),
			("HST @ 13.0", 13, "HST 13%"),
			("PST @ 9.975", 9.975, "PST 9.975%"),
			("GST @ 0.0", 0, "GST 0%"),
		]
		for description, rate, expected in cases:
			with self.subTest(description=description):
				tax = SimpleNamespace(description=description, rate=rate, charge_type="On Net Total")
				self.assertEqual(self.receipt.receipt_tax_label(tax), expected)
		actual = SimpleNamespace(description="Delivery", rate=0, charge_type="Actual")
		self.assertEqual(self.receipt.receipt_tax_label(actual), "Delivery")
