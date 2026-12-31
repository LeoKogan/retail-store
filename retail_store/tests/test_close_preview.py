"""Offline tests: web register denomination totals."""

import unittest

from retail_store.pos.web_denominations import total_from_counts, web_denominations


class ClosePreviewTest(unittest.TestCase):
	def test_excludes_penny_and_includes_nickel(self):
		keys = [d["key"] for d in web_denominations()]
		self.assertNotIn("0.01", keys)
		self.assertIn("0.05", keys)
		self.assertIn("100", keys)

	def test_running_total(self):
		self.assertEqual(total_from_counts({"20": 2, "0.25": 4, "0.05": 3}), 41.15)
		self.assertEqual(total_from_counts({"0.01": 3}), 0)
