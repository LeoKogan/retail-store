import unittest

try:
	import frappe  # noqa: F401
except ImportError as error:
	raise unittest.SkipTest("needs a bench") from error

from retail_store.pos.exchange import block_reason, split_exchange


class TestExchange(unittest.TestCase):
	def test_refund_difference(self):
		applied, refund, collect = split_exchange(25.20, 18.90)
		self.assertEqual(applied, 18.90)
		self.assertEqual(refund, 6.30)
		self.assertEqual(collect, 0)

	def test_collect_difference(self):
		applied, refund, collect = split_exchange(18.90, 25.20)
		self.assertEqual(applied, 18.90)
		self.assertEqual(refund, 0)
		self.assertEqual(collect, 6.30)

	def test_even_exchange(self):
		applied, refund, collect = split_exchange(25.20, 25.20)
		self.assertEqual((applied, refund, collect), (25.20, 0, 0))

	def test_return_only(self):
		applied, refund, collect = split_exchange(25.20, 0)
		self.assertEqual(applied, 0)
		self.assertEqual(refund, 25.20)

	def test_refuse_return_against_return(self):
		self.assertTrue(block_reason(is_return=1, grand_total=-10))

	def test_refuse_fully_returned(self):
		self.assertTrue(block_reason(is_return=0, grand_total=10, fully_returned=True))

	def test_allows_normal_sale(self):
		self.assertIsNone(block_reason(is_return=0, grand_total=25.20, fully_returned=False))
