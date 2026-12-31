import unittest

try:
	import frappe  # noqa: F401
except ImportError as error:
	raise unittest.SkipTest("needs a bench") from error

from retail_store.pos.register import sale_opening_error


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
