"""Configurable manual discount limits and settings permissions."""

import json
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]


class DiscountSettingsTest(unittest.TestCase):
	def test_settings_permissions_and_track_changes(self):
		settings = json.loads((ROOT / "retail_store/doctype/retail_store_settings/retail_store_settings.json").read_text())
		self.assertEqual(settings.get("track_changes"), 1)
		perms = {p["role"]: p for p in settings["permissions"]}
		self.assertEqual(perms["System Manager"].get("write"), 1)
		self.assertEqual(perms["Store Manager"].get("write"), 1)
		self.assertEqual(set(perms), {"System Manager", "Store Manager"})
		fields = {f["fieldname"] for f in settings["fields"]}
		self.assertTrue({"discount_limits_by_role", "default_manual_discount_limit", "promotions_ignore_discount_limit"} <= fields)
		child = json.loads((ROOT / "retail_store/doctype/discount_limit_role/discount_limit_role.json").read_text())
		self.assertEqual(child.get("istable"), 1)
		self.assertEqual({f["fieldname"] for f in child["fields"]}, {"role", "max_manual_discount", "unlimited"})

	def test_patch_is_listed(self):
		text = (ROOT / "patches.txt").read_text()
		self.assertIn("retail_store.patches.v0_7.seed_discount_limits_by_role", text)
