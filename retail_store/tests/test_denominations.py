"""Runs without a Frappe site: python3 -m unittest retail.tests.test_denominations"""

import unittest

from retail_store.pos.denominations import (
	CAD_DENOMINATIONS,
	CountError,
	parse_counts,
	to_amount,
	total_cents,
)


class TestDenominations(unittest.TestCase):
	def test_empty_count_is_zero_and_lists_every_denomination(self):
		lines = parse_counts({})
		self.assertEqual(len(lines), len(CAD_DENOMINATIONS))
		self.assertEqual(total_cents(lines), 0)

	def test_mixed_drawer(self):
		# 2 x $20, 1 x $5, 3 x $2, 7 x 5c, 4 x 25c = 40 + 5 + 6 + 0.35 + 1 = 52.35
		lines = parse_counts({"20": 2, "5": "1", "2": 3, "0.05": 7, "0.25": 4})
		self.assertEqual(total_cents(lines), 5235)
		self.assertEqual(to_amount(total_cents(lines)), 52.35)

	def test_no_float_drift(self):
		lines = parse_counts({"0.10": 3})
		self.assertEqual(to_amount(total_cents(lines)), 0.3)

	def test_blank_means_zero(self):
		self.assertEqual(total_cents(parse_counts({"20": "", "10": None})), 0)

	def test_rejects_bad_input(self):
		for bad in ({"20": -1}, {"20": 1.5}, {"20": "abc"}, {"0.01": 3}, {"20": 10**6}):
			with self.subTest(bad=bad), self.assertRaises(CountError):
				parse_counts(bad)

	def test_rejects_non_mapping(self):
		with self.assertRaises(CountError):
			parse_counts([1, 2])


if __name__ == "__main__":
	unittest.main()
