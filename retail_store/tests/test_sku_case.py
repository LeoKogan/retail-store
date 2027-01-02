"""Offline tests for the uppercase SKU rule on new Items.

Run: python3 -m unittest retail_store.tests.test_sku_case -v
Frappe and ERPNext are replaced by small fakes; no site is needed.
"""

import sys
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))


class Doc(dict):
	def __getattr__(self, key):
		return self.get(key)

	def __setattr__(self, key, value):
		self[key] = value

	def is_new(self):
		return self.get("__new", True)


def install_fakes(naming_by_series=False):
	frappe = types.ModuleType("frappe")
	frappe.db = types.SimpleNamespace(
		get_value=lambda *a, **k: "Template",
		get_default=lambda key: "Naming Series" if naming_by_series else "Item Code",
	)
	sys.modules["frappe"] = frappe

	erpnext = types.ModuleType("erpnext")
	controllers = types.ModuleType("erpnext.controllers")
	variant = types.ModuleType("erpnext.controllers.item_variant")

	def make_variant_item_code(template, template_name, doc):
		if doc.item_code:
			return
		abbrs = [a["abbr"] for a in doc.get("attributes") or []]
		doc.item_code = "{}-{}".format(template, "-".join(abbrs))

	variant.make_variant_item_code = make_variant_item_code
	sys.modules.update({
		"erpnext": erpnext,
		"erpnext.controllers": controllers,
		"erpnext.controllers.item_variant": variant,
	})


def autoname(doc, naming_by_series=False):
	"""Simplified ERPNext Item.autoname."""
	if naming_by_series and not doc.get("variant_of"):
		doc.name = "sto-item-2026-00001"
		doc.item_code = doc.name
	elif doc.get("variant_of") and not doc.get("item_code"):
		sys.modules["erpnext.controllers.item_variant"].make_variant_item_code(
			doc.variant_of, "Template", doc
		)
	doc.item_code = (doc.item_code or "").strip()
	doc.name = doc.item_code


class ItemSkuCaseTests(unittest.TestCase):
	def setUp(self):
		# Put the real modules back afterwards, so the fakes don't reach other tests.
		patcher = mock.patch.dict(sys.modules)
		patcher.start()
		self.addCleanup(patcher.stop)
		sys.modules.pop("retail_store.sku_case", None)
		install_fakes()
		from retail_store import sku_case

		self.sku_case = sku_case

	def insert(self, doc, series=False):
		self.sku_case.before_insert(doc)
		autoname(doc, series)
		self.sku_case.validate(doc)
		return doc

	def test_new_item_code_is_uppercase(self):
		doc = self.insert(Doc(item_code=" ali-ring01 ", item_name="ali ring"))
		self.assertEqual(doc.item_code, "ALI-RING01")
		self.assertEqual(doc.name, "ALI-RING01")
		self.assertEqual(doc.item_name, "ali ring")  # product name is not changed

	def test_variant_code_from_attributes_is_uppercase(self):
		doc = self.insert(Doc(variant_of="shirt", attributes=[{"abbr": "Blu"}, {"abbr": "m"}]))
		self.assertEqual(doc.item_code, "SHIRT-BLU-M")
		self.assertEqual(doc.name, "SHIRT-BLU-M")

	def test_naming_series_code_is_uppercase(self):
		doc = self.insert(Doc(item_name="x"), series=True)
		self.assertEqual(doc.item_code, "STO-ITEM-2026-00001")
		self.assertEqual(doc.name, "STO-ITEM-2026-00001")

	def test_existing_item_is_not_renamed(self):
		doc = Doc(item_code="ali-ring01", name="ali-ring01", __new=False)
		self.sku_case.validate(doc)
		self.assertEqual(doc.item_code, "ali-ring01")
		self.assertEqual(doc.name, "ali-ring01")

	def test_hooks_registered(self):
		text = (ROOT / "retail_store" / "hooks.py").read_text()
		self.assertIn("retail_store.sku_case.before_insert", text)
		self.assertIn("retail_store.sku_case.validate", text)


if __name__ == "__main__":
	unittest.main()
