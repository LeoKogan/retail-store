"""Offline tests: split and partial payments on the web register Pay screen."""

import unittest

from retail_store.pos.payments import apply_tender, cap_non_cash, change_due, paid_total, remaining


class PaymentMathTest(unittest.TestCase):
	def test_remaining_after_split(self):
		payments = [{"amount": 10}, {"amount": 5.5}]
		self.assertEqual(paid_total(payments), 15.5)
		self.assertEqual(remaining(20, payments), 4.5)
		self.assertEqual(change_due(20, payments), 0)

	def test_cash_overpay_is_change(self):
		preview = apply_tender(10, [{"amount": 4}], 10)
		self.assertEqual(preview["remaining"], 0)
		self.assertEqual(preview["change"], 4)
		self.assertTrue(preview["settled"])

	def test_partial_leaves_balance(self):
		preview = apply_tender(25, [], 10)
		self.assertEqual(preview["remaining"], 15)
		self.assertFalse(preview["settled"])

	def test_card_cannot_overpay(self):
		self.assertEqual(cap_non_cash(50, 12.34), 12.34)
		self.assertEqual(cap_non_cash(5, 12.34), 5)
