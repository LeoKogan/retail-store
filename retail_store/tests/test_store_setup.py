"""Offline tests for the step that asks for the stores after installing the app."""

import importlib
import json
import sys
import types
import unittest
from unittest import mock

MODULE = "retail_store.store_setup"
STORE = {"address_line1": "1 Main St", "city": "Calgary"}


class StoreSetupTest(unittest.TestCase):
	def setUp(self):
		f = types.ModuleType("frappe")
		f._ = lambda s: s
		f.bold = str
		f._dict = type("_dict", (dict,), {"__getattr__": dict.get, "__setattr__": dict.__setitem__})
		f.whitelist = lambda **kwargs: lambda fn: fn
		f.parse_json = lambda v: json.loads(v) if isinstance(v, str) else v
		f.ValidationError = type("ValidationError", (Exception,), {})
		f.PermissionError = type("PermissionError", (Exception,), {})
		f.roles = ["System Manager"]
		f.get_roles = lambda: f.roles

		def throw(message):
			raise f.ValidationError(message)

		def only_for(role):
			if role not in f.roles:
				raise f.PermissionError(role)

		f.throw, f.only_for = throw, only_for
		f.db = mock.Mock()
		f.db.exists.return_value = None
		f.db.get_single_value.return_value = "Retail - C"
		f.db.get_value.side_effect = lambda doctype, name, field: (
			self.warehouses.get(name["warehouse_name"]) if isinstance(name, dict) else "C"
		)
		self.warehouses = {}
		self.made = []

		def get_doc(values):
			doc = mock.Mock()
			doc.warehouse = values.get("warehouse")
			doc.name = values.get("warehouse_name") or values.get("outlet_name") or "ADDR"
			if values["doctype"] == "Warehouse":
				doc.name += " - C"
			doc.insert.side_effect = lambda: self.made.append(values) or doc
			return doc

		f.get_doc = get_doc
		nestedset = types.ModuleType("frappe.utils.nestedset")
		nestedset.get_descendants_of = lambda *args, **kwargs: ["West - C"]
		self.f = f
		self.registers = mock.Mock()
		self.registers.get_stores_without_register.return_value = [f._dict(name="Old", warehouse="Old - C")]
		run = self.registers.RegisterSetup.return_value
		run.new, run.kept, run.stops_rounding = {"POS Profile": ["R"]}, [], False
		patcher = mock.patch.dict(
			sys.modules,
			{
				"frappe": f,
				"frappe.utils": mock.Mock(cint=lambda value: int(value or 0)),
				"retail_store.register_setup": self.registers,
				"frappe.utils.nestedset": nestedset,
				"retail_store.install": mock.Mock(),
			},
		)
		patcher.start()
		self.addCleanup(patcher.stop)
		sys.modules.pop(MODULE, None)
		self.setup = importlib.import_module(MODULE)

	def made_of(self, doctype):
		return [values for values in self.made if values["doctype"] == doctype]

	def test_asks_only_system_managers_of_a_site_without_outlets(self):
		counts = {"Company": 1, "Store Outlets": 0}
		self.f.db.count.side_effect = counts.get
		self.assertTrue(self.setup.needs_stores())
		counts["Store Outlets"] = 1
		self.assertFalse(self.setup.needs_stores())
		counts.update({"Store Outlets": 0, "Company": 0})
		self.assertFalse(self.setup.needs_stores())
		counts["Company"] = 1
		self.f.roles = ["Store Manager"]
		self.assertFalse(self.setup.needs_stores())

	def test_new_store_gets_a_warehouse_in_the_group(self):
		self.assertEqual(self.setup.create_stores(json.dumps([{**STORE, "store_name": " East "}]))["Store Outlets"], ["East"])
		self.assertEqual(self.made_of("Warehouse")[0]["parent_warehouse"], "Retail - C")
		self.assertEqual(self.made_of("Store Outlets")[0]["warehouse"], "East - C")

	def test_warehouse_in_the_group_is_reused(self):
		self.warehouses["West"] = "West - C"
		self.setup.create_stores([{**STORE, "store_name": "West"}])
		self.assertEqual(self.made_of("Warehouse"), [])
		self.assertEqual(self.made_of("Store Outlets")[0]["warehouse"], "West - C")

	def test_warehouse_outside_the_group_is_refused(self):
		self.warehouses["Stores"] = "Stores - C"
		with self.assertRaises(self.f.ValidationError):
			self.setup.create_stores([{**STORE, "store_name": "Stores"}])

	def test_bad_rows_create_nothing(self):
		for rows in (
			[],
			[{**STORE, "store_name": "A"}, {"store_name": "B"}],
			[{**STORE, "store_name": "A"}, {**STORE, "store_name": "a"}],
		):
			with self.assertRaises(self.f.ValidationError):
				self.setup.create_stores(rows)
		self.assertEqual(self.made, [])

	def test_preview_writes_nothing(self):
		plan = self.setup.create_stores([{**STORE, "store_name": "East"}], registers={"payments": []}, preview=1)
		self.assertEqual(self.made, [])
		self.assertEqual((plan["Warehouse"], plan["POS Profile"]), (["East"], ["R"]))
		self.assertTrue(self.registers.RegisterSetup.call_args.kwargs["preview"])

	def test_stores_without_a_register_are_included_when_asked(self):
		run = self.registers.RegisterSetup.return_value.run
		self.setup.create_stores([], registers={"existing_stores": 1})
		self.assertEqual([row.name for row in run.call_args.args[0]], ["Old"])
		self.setup.create_stores([{**STORE, "store_name": "East"}], registers={"payments": []})
		self.assertEqual([row.name for row in run.call_args.args[0]], ["East"])

	def test_others_cannot_create_stores(self):
		self.f.roles = ["Store Manager"]
		with self.assertRaises(self.f.PermissionError):
			self.setup.create_stores([{**STORE, "store_name": "A"}])


if __name__ == "__main__":
	unittest.main()
