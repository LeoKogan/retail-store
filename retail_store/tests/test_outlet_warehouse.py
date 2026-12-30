"""Offline tests for the link between an outlet and its ERPNext warehouse."""

import importlib
import sys
import types
import unittest
from unittest import mock

CONTROLLER = "retail_store.retail_store.doctype.store_outlets.store_outlets"
PATCH = "retail_store.patches.v0_6.link_outlets_to_warehouses"


class OutletWarehouseTest(unittest.TestCase):
	def setUp(self):
		f = types.ModuleType("frappe")
		f._ = lambda s: s
		f.bold = str
		f.ValidationError = type("ValidationError", (Exception,), {})

		def throw(message):
			raise f.ValidationError(message)

		f.throw = throw
		f.db = mock.Mock()
		f.get_all = mock.Mock()
		document = types.ModuleType("frappe.model.document")
		document.Document = type("Document", (), {})
		nestedset = types.ModuleType("frappe.utils.nestedset")
		nestedset.get_ancestors_of = lambda doctype, name: ["Retail - C", "All - C"] if name == "West - C" else ["All - C"]
		f.db.get_single_value.return_value = None
		self.f = f
		patcher = mock.patch.dict(
			sys.modules,
			{
				"frappe": f,
				"frappe.model": types.ModuleType("frappe.model"),
				"frappe.model.document": document,
				"frappe.utils": types.ModuleType("frappe.utils"),
				# Sales goals have their own tests, in test_till_sales.py.
				"retail_store.goals": mock.Mock(),
				"frappe.utils.nestedset": nestedset,
			},
		)
		patcher.start()
		self.addCleanup(patcher.stop)
		for module in (CONTROLLER, PATCH):
			sys.modules.pop(module, None)

	def outlet(self, warehouse, changed=True):
		doc = importlib.import_module(CONTROLLER).StoreOutlets()
		doc.name = "West"
		doc.warehouse = warehouse
		doc.has_value_changed = lambda field: changed
		doc.is_new = lambda: False
		return doc

	def test_warehouse_is_optional(self):
		self.outlet(None).validate()
		self.f.db.get_value.assert_not_called()

	def test_group_warehouse_is_refused(self):
		self.f.db.get_value.side_effect = [1]
		with self.assertRaisesRegex(self.f.ValidationError, "group warehouse"):
			self.outlet("All - C").validate()

	def test_warehouse_of_another_outlet_is_refused(self):
		self.f.db.get_value.side_effect = [0, "South"]
		with self.assertRaisesRegex(self.f.ValidationError, "already belongs to outlet South"):
			self.outlet("South - C").validate()

	def test_free_warehouse_is_accepted(self):
		self.f.db.get_value.side_effect = [0, None]
		self.outlet("West - C").validate()

	def test_outlet_group_limits_the_choice(self):
		self.f.db.get_single_value.return_value = "Retail - C"
		self.f.db.get_value.side_effect = [0, None]
		self.outlet("West - C").validate()
		self.f.db.get_value.side_effect = [0, None]
		with self.assertRaisesRegex(self.f.ValidationError, "not in the outlet group"):
			self.outlet("Transit - C").validate()

	def test_patch_links_only_a_single_free_match(self):
		warehouses = {"West": ["West - C"], "Twice": ["Twice - A", "Twice - B"], "Taken": ["Taken - C"]}

		def get_all(doctype, filters=None, pluck=None):
			if doctype == "Warehouse":
				return warehouses.get(filters["warehouse_name"], [])
			return ["Taken - C"] if filters["warehouse"][1] == "set" else ["West", "Twice", "Taken", "Popup"]

		self.f.get_all.side_effect = get_all
		importlib.import_module(PATCH).execute()
		self.f.db.set_value.assert_called_once_with(
			"Store Outlets", "West", "warehouse", "West - C", update_modified=False
		)


if __name__ == "__main__":
	unittest.main()
