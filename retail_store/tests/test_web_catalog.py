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
