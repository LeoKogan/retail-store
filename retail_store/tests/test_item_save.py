"""Item save regression tests. Run on a test site:
bench --site <site> run-tests --app retail_store --module retail_store.tests.test_item_save
"""

import json
import unittest
import uuid

try:
	import frappe
except ImportError as error:
	raise unittest.SkipTest("needs a bench") from error


class TestItemSave(unittest.TestCase):
	def setUp(self):
		if not getattr(getattr(frappe, "local", None), "db", None):
			self.skipTest("needs a connected Frappe site")
		frappe.set_user("Administrator")
		self.suffix = uuid.uuid4().hex[:10].upper()
		self.counter = 0

	def tearDown(self):
		frappe.db.rollback()

	def make_item(self, linked=False):
		self.counter += 1
		code = f"TEMP-ITEM-SAVE-{self.suffix}-{self.counter}"
		item = frappe.get_doc(
			{
				"doctype": "Item",
				"item_code": code,
				"item_name": "Temporary Item save test",
				"item_group": "All Item Groups",
				"stock_uom": "Nos",
				"is_stock_item": 0,
				"description": "Original test description",
			}
		).insert()
		if linked:
			if "webshop" not in frappe.get_installed_apps():
				self.skipTest("needs the webshop app")
			frappe.get_doc(
				{
					"doctype": "Website Item",
					"item_code": item.name,
					"web_item_name": item.item_name,
					"item_group": item.item_group,
					"published": 0,
				}
			).insert()
		return item.name

	def desk_save(self, name, **changes):
		from frappe.desk.form.save import savedocs

		data = json.loads(frappe.as_json(frappe.get_doc("Item", name).as_dict()))
		data.update(changes)
		savedocs(json.dumps(data), "Save")
		return frappe.get_doc("Item", name)

	def check_saves(self, linked):
		name = self.make_item(linked=linked)
		unchanged = self.desk_save(name)
		self.assertEqual(unchanged.item_name, "Temporary Item save test")
		self.assertEqual(unchanged.description, "Original test description")

		from frappe import client

		client.save(json.loads(frappe.as_json(unchanged.as_dict())))

		changed = self.desk_save(
			name, item_name="Changed temporary Item", description="Changed test description"
		)
		self.assertEqual(changed.item_name, "Changed temporary Item")
		self.assertEqual(changed.description, "Changed test description")
		if linked:
			web = frappe.db.get_value(
				"Website Item", {"item_code": name}, ["item_name", "description"], as_dict=True
			)
			self.assertEqual(web.item_name, "Changed temporary Item")
			self.assertEqual(web.description, "Changed test description")

	def test_save_unchanged_and_changed_item(self):
		self.check_saves(linked=False)

	def test_save_unchanged_and_changed_item_with_website_item(self):
		self.check_saves(linked=True)

	def test_validation_without_previous_snapshot(self):
		name = self.make_item()
		item = frappe.get_doc("Item", name)
		item.__dict__.pop("_doc_before_save", None)
		item.description = "Validated without a previous snapshot"
		item.validate()
		self.assertIsNotNone(item.get_doc_before_save())
		self.assertEqual(item.get_doc_before_save().description, "Original test description")

		item = frappe.get_doc("Item", name)
		item.__dict__.pop("_doc_before_save", None)
		item.run_method("on_update")

	def test_existing_snapshot_is_preserved(self):
		name = self.make_item()
		item = frappe.get_doc("Item", name)
		item.load_doc_before_save()
		previous = item.get_doc_before_save()
		item.validate()
		self.assertIs(item.get_doc_before_save(), previous)

		item._doc_before_save = None
		item._ensure_item_previous_version()
		self.assertIsNone(item.get_doc_before_save())

	def test_product_id_remains_immutable(self):
		if not frappe.get_meta("Item").has_field("product_id"):
			self.skipTest("Item.product_id is not installed")
		name = self.make_item()
		pid = "TEMP-PID-" + self.suffix
		self.desk_save(name, product_id=pid)
		self.assertEqual(self.desk_save(name).product_id, pid)
		for value in (pid + "-OTHER", ""):
			with self.assertRaises(frappe.ValidationError):
				self.desk_save(name, product_id=value)
			self.assertEqual(frappe.db.get_value("Item", name, "product_id"), pid)

		item = frappe.get_doc("Item", name)
		item.__dict__.pop("_doc_before_save", None)
		item.product_id = pid + "-DIRECT"
		with self.assertRaises(frappe.ValidationError):
			item.run_method("validate")

	def test_webshop_controller_is_preserved(self):
		from retail_store.webshop.item import ItemPreviousVersionMixin

		name = self.make_item()
		item = frappe.get_doc("Item", name)
		self.assertIsInstance(item, ItemPreviousVersionMixin)
		if "webshop" in frappe.get_installed_apps():
			from webshop.webshop.doctype.override_doctype.item import WebshopItem

			self.assertIsInstance(item, WebshopItem)
