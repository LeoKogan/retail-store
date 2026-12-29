"""Offline tests: the till follows POS Settings invoice type."""

import unittest

from retail_store.pos.invoice_mode import (
	item_doctype,
	normalize_invoice_type,
	sale_doctype,
	uses_sales_invoice,
)


class InvoiceModeTest(unittest.TestCase):
	def test_sales_invoice_is_the_v16_default(self):
		self.assertEqual(normalize_invoice_type(None), "Sales Invoice")
		self.assertEqual(normalize_invoice_type(""), "Sales Invoice")
		self.assertEqual(sale_doctype("Sales Invoice"), "Sales Invoice")
		self.assertTrue(uses_sales_invoice("Sales Invoice"))
		self.assertEqual(item_doctype("Sales Invoice"), "Sales Invoice Item")

	def test_pos_invoice_mode_keeps_pos_invoice(self):
		self.assertEqual(normalize_invoice_type("POS Invoice"), "POS Invoice")
		self.assertEqual(sale_doctype("POS Invoice"), "POS Invoice")
		self.assertFalse(uses_sales_invoice("POS Invoice"))
		self.assertEqual(item_doctype("POS Invoice"), "POS Invoice Item")
