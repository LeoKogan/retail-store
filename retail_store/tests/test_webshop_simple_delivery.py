import importlib
import sys
import types
import unittest
from unittest import mock

from retail_store.webshop import shipping


def _load_setup():
	frappe = types.ModuleType("frappe")
	utils = types.ModuleType("frappe.utils")
	utils.cint = lambda v=0: int(v or 0)
	frappe.utils = utils
	with mock.patch.dict(sys.modules, {"frappe": frappe, "frappe.utils": utils}):
		sys.modules.pop("retail_store.webshop.shipping_setup", None)
		try:
			return importlib.import_module("retail_store.webshop.shipping_setup")
		finally:
			sys.modules.pop("retail_store.webshop.shipping_setup", None)


class TestSimpleDelivery(unittest.TestCase):
	@classmethod
	def setUpClass(cls):
		try:
			import frappe  # noqa: F401
		except ImportError:
			cls.setup = _load_setup()
		else:
			from retail_store.webshop import shipping_setup

			cls.setup = shipping_setup

	def test_previous_examples_are_recognized(self):
		rows = self.setup.previous_example_rates()
		self.assertEqual(len(rows), 19)
		for row in rows:
			self.assertTrue(self.setup.is_unchanged_previous_example(dict(row, enabled=1)), row)

	def test_staff_edits_are_preserved(self):
		row = dict(self.setup.previous_example_rates()[0], enabled=1)
		for key, value in (
			("rate", 9), ("free_over", 0), ("service_name", "Courier"), ("zone", "Ontario / Quebec"),
			("transit_time", ""), ("note", "My price"), ("order_from", 10), ("local_postal_codes", "T2P"),
		):
			edited = dict(row, **{key: value})
			self.assertFalse(self.setup.is_unchanged_previous_example(edited), key)
		for new in self.setup.SIMPLE_RATES:
			self.assertFalse(self.setup.is_unchanged_previous_example(new))

	def test_calgary_list(self):
		local = self.setup.SIMPLE_RATES[0]
		self.assertEqual(local["rate_type"], "Local delivery")
		self.assertEqual([r["rate"] for r in self.setup.SIMPLE_RATES], [10, 20, 35])

		def applies(code):
			return shipping.rate_applies(local, distance=None, subtotal=1, weight_kg=0, postal_code=code)

		for code in ("T1Y 1A1", "T2P 1J9", "T3B 5X4"):
			self.assertTrue(applies(code), code)
		for code in ("T5J 2N2", "V6B 1A1", "T3Z 1A1", "T3T 0E5", "T4A 0A1"):
			self.assertFalse(applies(code), code)

	def test_countries_and_zip(self):
		self.assertEqual(shipping.normalize_country(None), "Canada")
		self.assertEqual(shipping.normalize_country("US"), "United States")
		self.assertEqual(shipping.normalize_country("United States"), "United States")
		self.assertIsNone(shipping.normalize_country("Mexico"))
		for code in ("98101", "98101-1234", "00501"):
			self.assertTrue(shipping.US_ZIP_RE.match(code), code)
		for code in ("", "9810", "981011", "98101-12", "981011234", "ABCDE", "T2P 1J9"):
			self.assertFalse(shipping.US_ZIP_RE.match(code), code)
