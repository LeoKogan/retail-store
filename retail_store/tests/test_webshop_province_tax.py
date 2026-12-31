import importlib
import sys
import types
import unittest
from unittest import mock

from retail_store.webshop import shipping


def _load():
	try:
		import frappe  # noqa: F401
	except ImportError:
		frappe = types.ModuleType("frappe")
		frappe._ = lambda text: text
		utils = types.ModuleType("frappe.utils")
		utils.cint = lambda v=0: int(v or 0)
		utils.flt = lambda v=0: float(v or 0)
		frappe.utils = utils
		with mock.patch.dict(sys.modules, {"frappe": frappe, "frappe.utils": utils}):
			name = "retail_store.webshop.province_tax"
			sys.modules.pop(name, None)
			try:
				return importlib.import_module(name)
			finally:
				sys.modules.pop(name, None)
	from retail_store.webshop import province_tax

	return province_tax


class TestProvinceTax(unittest.TestCase):
	@classmethod
	def setUpClass(cls):
		cls.tax = _load()

	def test_matching_provinces(self):
		for province, postal in [
			("AB", "T5J 2N2"), ("BC", "v6b1a1"), ("ON", "M5V 2T6"), ("NS", "B3H 1A1"),
			("NB", "E1C 1A1"), ("NL", "A1C 1A1"), ("PE", "C1A 1A1"), ("QC", "H2X 1Y4"),
			("NT", "X1A 2L9"), ("NU", "X0A 0H0"), ("Ontario", "K1A 0B1"),
		]:
			self.assertIsNone(self.tax.province_mismatch(province, postal), (province, postal))

	def test_mismatch_message(self):
		message = self.tax.province_mismatch("AB", "M5V 2T6")
		self.assertIn("Ontario", message)
		self.assertIn("Alberta", message)
		self.assertIn("M5V 2T6", message)

	def test_tax_account_lookup(self):
		def find(names, tax):
			fake = types.SimpleNamespace(get_all=lambda *a, **k: [
				types.SimpleNamespace(name=n + " - CG", account_name=n) for n in names
			])
			with mock.patch.object(self.tax, "frappe", fake):
				return self.tax.find_tax_account("Crafted Goods", tax)

		self.assertEqual(find(["GST", "HST"], "HST"), "HST - CG")
		self.assertEqual(find(["GST"], "HST"), "GST - CG")
		self.assertEqual(find(["GST", "GST/HST Payable"], "HST"), "GST/HST Payable - CG")
		self.assertIsNone(find(["PST 7%", "Migration GST Collected"], "HST"))

	def test_missing_weight(self):
		self.assertEqual(shipping.package_weight_kg([(2, None, None), (1, 0, "kg")], 0.5, 0.1), 1.6)
		self.assertEqual(shipping.package_weight_kg([(1, None, None)], 0, 0), 0.5)


if __name__ == "__main__":
	unittest.main()
