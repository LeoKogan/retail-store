"""Offline tests for Retail Store Settings defaults that a Single never stored."""

import importlib
import sys
import types
import unittest
from unittest import mock


class TestReportSettingsDefaults(unittest.TestCase):
	def setUp(self):
		self.stored = {}
		self.written = []

		frappe = types.ModuleType("frappe")
		frappe.db = types.SimpleNamespace(
			sql=lambda *a, **k: [types.SimpleNamespace(field=name) for name in self.stored],
			set_single_value=lambda dt, field, value, update_modified=False: self.written.append((field, value)),
		)
		frappe.clear_document_cache = mock.Mock()
		patcher = mock.patch.dict(sys.modules, {"frappe": frappe})
		patcher.start()
		self.addCleanup(patcher.stop)
		sys.modules.pop("retail_store.patches.v0_8.seed_report_settings_defaults", None)
		self.addCleanup(sys.modules.pop, "retail_store.patches.v0_8.seed_report_settings_defaults", None)
		self.patch = importlib.import_module("retail_store.patches.v0_8.seed_report_settings_defaults")

	def test_defaults_come_from_the_doctype(self):
		defaults = self.patch.doctype_defaults()
		self.assertEqual(defaults["nightly_report_hour"], "23")
		self.assertEqual(defaults["product_health_hour"], "10")
		self.assertEqual(defaults["hourly_report_hours_wed_sat"], "10-19")
		self.assertEqual(defaults["hourly_report_hours_sun_tue"], "10-17")
		self.assertEqual(defaults["health_check_negative_stock"], "1")
		self.assertEqual(defaults["health_check_sku_format"], "1")
		for switch in self.patch.SEND_SWITCHES:
			self.assertNotIn(switch, defaults)

	def test_writes_only_unset_fields(self):
		self.stored = {"nightly_report_hour": "0", "health_check_sku_format": "0"}
		self.patch.execute()
		written = dict(self.written)
		self.assertNotIn("nightly_report_hour", written)
		self.assertNotIn("health_check_sku_format", written)
		self.assertEqual(written["product_health_hour"], "10")
		self.assertEqual(written["hourly_report_hours_wed_sat"], "10-19")
		self.assertEqual(written["hourly_report_hours_sun_tue"], "10-17")
		self.assertEqual(written["health_check_negative_stock"], "1")
		for switch in self.patch.SEND_SWITCHES:
			self.assertNotIn(switch, written)

	def test_patch_is_listed(self):
		from pathlib import Path

		text = (Path(__file__).resolve().parents[1] / "patches.txt").read_text()
		self.assertIn("retail_store.patches.v0_8.seed_report_settings_defaults", text)
