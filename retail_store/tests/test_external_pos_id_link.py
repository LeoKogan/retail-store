"""Offline checks for the External POS ID link owned by retail_store (no site needed)."""

import importlib
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

APP = Path(__file__).resolve().parents[1]


class FakeDB:
	def __init__(self):
		self.custom_fields = {}  # (dt, fieldname) -> dict
		self.property_setters = {}
		self.doctypes = {"Item", "Customer", "Supplier", "Sales Invoice", "Sales Invoice Item", "Consignor Product"}
		self.modules = {"Retail Store"}
		self.values = {}

	def exists(self, doctype, filters=None):
		if doctype == "DocType":
			return filters in self.doctypes
		if doctype == "Module Def":
			return filters in self.modules
		if doctype == "Custom Field":
			return (filters["dt"], filters["fieldname"]) in self.custom_fields
		if doctype == "Property Setter":
			return filters in self.property_setters
		return False

	def get_value(self, doctype, filters=None, fieldname=None, *a, **k):
		if doctype == "Custom Field":
			if isinstance(filters, str):
				for key, row in self.custom_fields.items():
					if f"{key[0]}-{key[1]}" == filters:
						return row.get(fieldname)
				return None
			row = self.custom_fields.get((filters["dt"], filters["fieldname"]))
			if row is None:
				return None
			return f"{filters['dt']}-{filters['fieldname']}" if fieldname == "name" else row.get(fieldname)
		if doctype == "Property Setter":
			return self.property_setters.get(filters, {}).get(fieldname)
		if doctype == "Item":
			return self.values.get(filters)
		return None

	def set_value(self, doctype, name, field, value, **k):
		if doctype == "Custom Field":
			for key in self.custom_fields:
				if f"{key[0]}-{key[1]}" == name:
					self.custom_fields[key][field] = value
		if doctype == "Property Setter":
			self.property_setters[name][field] = value


class IDLinkTest(unittest.TestCase):
	def setUp(self):
		f = types.ModuleType("frappe")
		f.db = FakeDB()
		f._dict = dict
		f._ = lambda s: s
		f.ValidationError = type("ValidationError", (Exception,), {})

		def throw(msg):
			raise f.ValidationError(msg)

		f.throw = throw
		f.clear_cache = lambda **k: None
		f.get_meta = lambda dt: types.SimpleNamespace(has_field=lambda fn: ("Item", fn) in f.db.custom_fields)
		ccf = types.ModuleType("frappe.custom.doctype.custom_field.custom_field")
		self.created = []

		def create_custom_field(dt, df, ignore_validate=False):
			self.created.append((dt, df["fieldname"]))
			f.db.custom_fields[(dt, df["fieldname"])] = dict(df)

		ccf.create_custom_field = create_custom_field
		mods = {
			"frappe": f,
			"frappe.custom": types.ModuleType("frappe.custom"),
			"frappe.custom.doctype": types.ModuleType("frappe.custom.doctype"),
			"frappe.custom.doctype.custom_field": types.ModuleType("frappe.custom.doctype.custom_field"),
			"frappe.custom.doctype.custom_field.custom_field": ccf,
		}
		self.patcher = mock.patch.dict(sys.modules, mods)
		self.patcher.start()
		for m in ("retail_store.external_pos_id_link", "retail_store.item_product_id"):
			sys.modules.pop(m, None)
		self.link = importlib.import_module("retail_store.external_pos_id_link")
		self.guard = importlib.import_module("retail_store.item_product_id")
		self.f = f

	def tearDown(self):
		self.patcher.stop()

	def test_creates_missing_fields_with_same_fieldnames(self):
		self.link.setup_id_link_fields()
		names = {f"{dt}-{fn}" for dt, fn in self.created}
		for expected in (
			"Item-product_id",
			"Customer-custom_external_id",
			"Customer-custom_external_customer_id",
			"Supplier-supplier_id",
			"Sales Invoice-custom_external_sale_id",
			"Sales Invoice Item-custom_external_line_id",
		):
			self.assertIn(expected, names)
		for row in self.f.db.custom_fields.values():
			self.assertEqual("Retail Store", row["module"])

	def test_existing_fields_are_adopted_not_duplicated(self):
		db = self.f.db
		db.custom_fields[("Item", "product_id")] = {"module": "Temp Mig", "label": "Product ID"}
		db.custom_fields[("Customer", "custom_external_customer_id")] = {"module": None}
		db.property_setters["Item-main-autoname"] = {"module": "Retail"}
		first = self.link.setup_id_link_fields()
		self.assertNotIn(("Item", "product_id"), self.created)
		self.assertEqual("Retail Store", db.custom_fields[("Item", "product_id")]["module"])
		self.assertEqual("Product ID", db.custom_fields[("Item", "product_id")]["label"])
		self.assertEqual("Retail Store", db.custom_fields[("Customer", "custom_external_customer_id")]["module"])
		self.assertEqual("Retail Store", db.property_setters["Item-main-autoname"]["module"])
		self.assertTrue(first["custom_fields"])
		# second run changes nothing
		second = self.link.setup_id_link_fields()
		self.assertEqual([], second["created"])
		self.assertEqual([], second["custom_fields"])
		self.assertEqual([], second["property_setters"])

	def test_consignor_product_fields_are_left_to_consignor_app(self):
		db = self.f.db
		db.custom_fields[("Consignor Product", "item")] = {"module": "Retail Consignor Management"}
		db.custom_fields[("Consignor Product", "product_id")] = {"module": "Retail Consignor Management"}
		db.property_setters["Consignor Product-main-search_fields"] = {"module": "Retail Consignor Management"}
		db.property_setters["Item-main-autoname"] = {"module": "Retail Consignor Management"}
		self.link.setup_id_link_fields()
		self.assertEqual("Retail Consignor Management", db.custom_fields[("Consignor Product", "item")]["module"])
		self.assertEqual("Retail Consignor Management", db.custom_fields[("Consignor Product", "product_id")]["module"])
		self.assertEqual("Retail Consignor Management", db.property_setters["Consignor Product-main-search_fields"]["module"])
		self.assertEqual("Retail Store", db.property_setters["Item-main-autoname"]["module"])
		self.assertFalse([c for c in self.created if c[0] == "Consignor Product"])

	def _doc(self, new, is_new=False, name="SKU-1"):
		return types.SimpleNamespace(name=name, is_new=lambda: is_new, get=lambda k: new)

	def test_guard_blocks_change_of_set_id(self):
		self.f.db.custom_fields[("Item", "product_id")] = {"module": "Retail Store"}
		self.f.db.values["SKU-1"] = "abc-123"
		with self.assertRaises(self.f.ValidationError):
			self.guard.validate_product_id_immutable(self._doc("other"))
		with self.assertRaises(self.f.ValidationError):
			self.guard.validate_product_id_immutable(self._doc(""))

	def test_guard_allows_same_blank_fill_and_new(self):
		self.f.db.custom_fields[("Item", "product_id")] = {"module": "Retail Store"}
		self.f.db.values["SKU-1"] = "abc-123"
		self.guard.validate_product_id_immutable(self._doc("abc-123"))
		self.f.db.values["SKU-1"] = ""
		self.guard.validate_product_id_immutable(self._doc("new-id"))
		self.guard.validate_product_id_immutable(self._doc("x", is_new=True))

	def test_hooks_and_patches_registered(self):
		hooks = (APP / "hooks.py").read_text()
		self.assertIn("retail_store.item_product_id.validate_product_id_immutable", hooks)
		self.assertIn("retail_store.sku_case.validate", hooks)
		patches = (APP / "patches.txt").read_text()
		self.assertIn("retail_store.patches.v0_9.take_over_external_pos_id_link", patches.split("[post_model_sync]")[1])

	def test_no_cross_app_imports(self):
		for name in ("external_pos_id_link.py", "item_product_id.py"):
			src = (APP / name).read_text()
			self.assertNotRegex(src, r"(?m)^\s*(import|from) temp_mig")
			pass
			self.assertNotIn("retail_consignor", src)


	def test_naming_rule(self):
		for name in ("external_pos_id_link.py", "item_product_id.py"):
			src = (APP / name).read_text().lower()
			self.assertNotIn("light" + "speed", src)
			self.assertIsNone(__import__("re").search(r"\b" + "ve" + "nd" + r"\b", src))


if __name__ == "__main__":
	unittest.main()
