"""Offline tests: CAD cash nickel rounding preview."""

import unittest

from retail_store.pos.cash_rounding import round_cash_amount


class CashRoundingTest(unittest.TestCase):
	def test_lightspeed_example_rounds_down(self):
		self.assertEqual(round_cash_amount(0.37, "CAD"), 0.35)

	def test_rounds_up_from_eight(self):
		self.assertEqual(round_cash_amount(0.38, "CAD"), 0.40)

	def test_already_on_a_nickel(self):
		self.assertEqual(round_cash_amount(1.25, "CAD"), 1.25)
