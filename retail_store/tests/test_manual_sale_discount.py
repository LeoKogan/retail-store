
"""Manual whole-sale discount beside a transaction promotion."""

from unittest.mock import patch

import unittest

try:
	import frappe  # noqa: F401
except ImportError as error:
	raise unittest.SkipTest("needs a bench") from error

from retail_store.tests.test_line_pricing import Row, TestLinePricing


class TestManualSaleDiscount(TestLinePricing):
	def test_manual_sale_discount_spreads_on_lines_and_keeps_promotion(self):
		data = self.cart(
			[{"item_code": "TOTE", "qty": 1, "rate": 40}],
			pricing_rule="PROMO",
			additional_discount_percentage=25,
			manual_whole_sale=1,
			manual_sale_discount_percentage=10,
		)
		self.promotion = Row(name="PROMO", apply_on="Transaction", discount_percentage=25, discount_amount=0)
		with patch.object(self.log, "validate_selected_discount"):
			doc = self.build(data)
		self.assertEqual(doc.additional_discount_percentage, 25)
		self.assertEqual(doc.retail_manual_discount_percentage, 10)
		self.assertEqual(doc.items[0].rate, 36)
		self.assertEqual(doc.net_total, 27)
		self.assertEqual(doc.total_taxes_and_charges, 1.35)

	def test_manual_sale_discount_over_limit_is_refused_per_line(self):
		self.limit = 25
		data = self.cart(
			[
				{"item_code": "TOTE", "qty": 1, "rate": 40},
				{"item_code": "MUG", "qty": 1, "rate": 20},
			],
			pricing_rule="PROMO",
			additional_discount_percentage=25,
			manual_whole_sale=1,
			manual_sale_discount_percentage=30,
		)
		self.promotion = Row(name="PROMO", apply_on="Transaction", discount_percentage=25, discount_amount=0)
		with patch.object(self.log, "validate_selected_discount"):
			with self.assertRaises(Exception) as caught:
				self.build(data)
		self.assertIn("discounted 30%", str(caught.exception))
