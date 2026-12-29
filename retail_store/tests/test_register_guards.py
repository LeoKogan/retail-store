import unittest

from retail_store.pos.register import return_block_reason, sale_opening_error


class OpenRegisterCheckoutTest(unittest.TestCase):
	def test_no_opening_is_rejected(self):
		self.assertEqual(
			sale_opening_error(None, "CFM West Register"),
			"Open the register before taking a payment.",
		)

	def test_opening_for_another_profile_is_rejected(self):
		message = sale_opening_error({"pos_profile": "dssdf"}, "CFM West Register")
		self.assertIn("CFM West Register", message)
		self.assertIn("dssdf", message)

	def test_opening_for_the_same_profile_is_allowed(self):
		self.assertIsNone(sale_opening_error({"pos_profile": "CFM West Register"}, "CFM West Register"))


class ReturnGuardTest(unittest.TestCase):
	def test_return_of_a_return_is_rejected(self):
		self.assertEqual(
			return_block_reason(is_return=1, grand_total=-10, fully_returned=False),
			"This invoice is itself a return and cannot be returned.",
		)

	def test_negative_total_is_rejected(self):
		self.assertEqual(
			return_block_reason(is_return=0, grand_total=-5, fully_returned=False),
			"A sale with a negative total cannot be returned.",
		)

	def test_fully_returned_sale_is_rejected(self):
		self.assertEqual(
			return_block_reason(is_return=0, grand_total=20, fully_returned=True),
			"This sale has already been fully returned.",
		)

	def test_normal_sale_can_be_returned(self):
		self.assertIsNone(return_block_reason(is_return=0, grand_total=20, fully_returned=False))
