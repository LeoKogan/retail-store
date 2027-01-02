import unittest

try:
	import frappe
	from frappe.tests import IntegrationTestCase
except ImportError as error:
	raise unittest.SkipTest("needs a bench") from error


class TestWebCatalog(IntegrationTestCase):
	def tearDown(self):
		frappe.db.rollback()

	def test_products_list_without_the_webshop_app(self):
		from retail_store.pos.catalog import list_products

		self.assertIn("rows", list_products({}))
		self.assertIn("rows", list_products({"channel": "Online"}))

	def test_a_promotion_with_a_code_needs_the_code(self):
		from retail_store.pos.catalog import save_promotion

		save_promotion({"title": "Test code", "discount_percentage": 5, "coupon_code": "TESTCODE5"})
		save_promotion({"title": "Test open", "discount_percentage": 5})
		based = lambda title: frappe.db.get_value("Pricing Rule", {"title": title}, "coupon_code_based")
		self.assertEqual(based("Test code"), 1)
		self.assertEqual(based("Test open"), 0)

	def make_item(self, code, **values):
		return frappe.get_doc(
			{
				"doctype": "Item",
				"item_code": code,
				"item_name": values.pop("item_name", code),
				"item_group": frappe.db.get_value("Item Group", {"is_group": 0}, "name"),
				"stock_uom": "Nos",
				**values,
			}
		).insert()

	def make_family(self):
		frappe.get_doc(
			{
				"doctype": "Item Attribute",
				"attribute_name": "ZZ Size",
				"item_attribute_values": [
					{"attribute_value": "Small", "abbr": "S"},
					{"attribute_value": "Medium", "abbr": "M"},
					{"attribute_value": "Large", "abbr": "L"},
				],
			}
		).insert()
		self.make_item(
			"ZZ-SHIRT",
			item_name="ZZ Shirt",
			has_variants=1,
			attributes=[{"attribute": "ZZ Size"}],
			image="/files/main.jpg",
			description="<p>Soft &amp; warm<script>x()</script></p><p>Cotton</p>",
		)
		for size, image in (("Large", "/files/large.jpg"), ("Small", None), ("Medium", "javascript:x()")):
			self.make_item(
				f"ZZ-SHIRT-{size[0]}",
				item_name=f"ZZ Shirt {size}",
				variant_of="ZZ-SHIRT",
				attributes=[{"attribute": "ZZ Size", "attribute_value": size}],
			)
			# ERPNext copies the main product's picture to a new variant; imports don't.
			frappe.db.set_value("Item", f"ZZ-SHIRT-{size[0]}", "image", image)

	def test_products_list_has_pictures(self):
		from retail_store.pos.catalog import list_products

		self.make_family()
		rows = {row["item_code"]: row["image"] for row in list_products({"search": "ZZ-SHIRT"})["rows"]}
		self.assertEqual(
			rows, {"ZZ-SHIRT-L": "/files/large.jpg", "ZZ-SHIRT-S": "/files/main.jpg", "ZZ-SHIRT-M": "/files/main.jpg"}
		)

	def test_products_list_has_pages(self):
		from retail_store.pos.catalog import list_products

		for number in range(5):
			self.make_item(f"ZZ-PAGE-{number}", item_name="ZZ Same name")
		page = lambda start: list_products({"search": "ZZ-PAGE"}, start=start, limit=2)
		codes = [row["item_code"] for start in (0, 2, 4) for row in page(start)["rows"]]
		self.assertEqual(codes, [f"ZZ-PAGE-{number}" for number in range(5)])
		self.assertEqual(page(0)["total"], 5)
		self.assertEqual(page(50)["start"], 4)  # past the end: the last page
		self.assertEqual(list_products({"search": "ZZ-NOT-THERE"})["total"], 0)

	def test_search_by_barcode_and_supplier_code(self):
		from retail_store.pos.catalog import list_products

		supplier = frappe.get_doc({"doctype": "Supplier", "supplier_name": "ZZ Supplier"}).insert().name
		self.make_item("ZZ-MUG", barcodes=[{"barcode": "ZZ99887766"}])
		self.make_item("ZZ-CUP", supplier_items=[{"supplier": supplier, "supplier_part_no": "QQ99887766"}])
		# The search also matches this one's name.
		self.make_item("ZZ-BOWL", item_name="Bowl 99887766")
		found = lambda **filters: {row["item_code"] for row in list_products(filters)["rows"]}
		self.assertEqual(found(search="ZZ99887766"), {"ZZ-MUG"})
		self.assertEqual(found(search="QQ99887766"), {"ZZ-CUP"})
		self.assertEqual(found(search="99887766"), {"ZZ-MUG", "ZZ-CUP", "ZZ-BOWL"})
		self.assertEqual(found(search="99887766", supplier=supplier), {"ZZ-CUP"})

	def test_product_page_lists_every_variant(self):
		from retail_store.pos.catalog import get_product_page

		self.make_family()
		frappe.db.set_value("Item", "ZZ-SHIRT-M", "disabled", 1)
		page = get_product_page("ZZ-SHIRT-L")
		self.assertEqual([row["options"][0]["value"] for row in page["rows"]], ["Small", "Medium", "Large"])
		self.assertEqual([row["disabled"] for row in page["rows"]], [0, 1, 0])
		self.assertEqual((page["main_name"], page["image"]), ("ZZ Shirt", "/files/large.jpg"))
		main = get_product_page("ZZ-SHIRT")
		self.assertEqual(len(main["rows"]), 3)
		self.assertIn("Soft & warm", main["description"])
		self.assertNotIn("<", main["description"])

	def test_product_page_without_variants(self):
		from retail_store.pos.catalog import get_product_page

		self.make_item("ZZ-MUG", description="ZZ-MUG")
		warehouse = frappe.db.get_value("Warehouse", {"is_group": 0}, "name")
		frappe.get_doc(
			{"doctype": "Bin", "item_code": "ZZ-MUG", "warehouse": warehouse, "actual_qty": 4, "stock_uom": "Nos"}
		).db_insert()
		page = get_product_page("ZZ-MUG")
		self.assertFalse(page["is_family"])
		self.assertEqual(page["description"], "")
		self.assertEqual([row["item_code"] for row in page["rows"]], ["ZZ-MUG"])
		self.assertEqual((page["rows"][0]["available_to_sell"], sum(page["rows"][0]["stock"])), (4, 4))
		self.assertRaises(frappe.DoesNotExistError, get_product_page, "ZZ-NOT-THERE")

	def test_product_page_is_for_staff(self):
		from retail_store.pos.catalog import get_product_page

		self.make_item("ZZ-MUG")
		frappe.set_user("Guest")
		try:
			self.assertRaises(frappe.PermissionError, get_product_page, "ZZ-MUG")
		finally:
			frappe.set_user("Administrator")
