"""Offline tests: till staff see the company's address, and nobody else's."""

import importlib
import sys
import types
import unittest
from unittest import mock


class TillAddressTest(unittest.TestCase):
	def setUp(self):
		f = types.ModuleType("frappe")
		f.whitelist = lambda **kwargs: lambda fn: fn
		f.has_permission = lambda doctype, ptype: self.may_sell
		f.get_all = lambda *args, filters, **kwargs: [
			types.SimpleNamespace(link_doctype=doctype, link_name=name) for doctype, name in self.links[filters["parent"]]
		]
		self.may_sell = True
		self.links = {
			"Shop": [("Company", "C"), ("Warehouse", "West - C")],
			"Shared": [("Company", "C"), ("Customer", "Ann")],
			"Ann": [("Customer", "Ann")],
		}
		self.standard = mock.Mock(
			get_address_display=lambda name: "standard",
			render_address=lambda name, check_permissions: "shown",
			get_default_address=lambda doctype, name: self.default,
		)
		self.default = "Shop"
		names = ["frappe.contacts", "frappe.contacts.doctype", "frappe.contacts.doctype.address"]
		patcher = mock.patch.dict(
			sys.modules,
			{
				"frappe": f,
				**{name: types.ModuleType(name) for name in names},
				"frappe.contacts.doctype.address.address": self.standard,
			},
		)
		patcher.start()
		self.addCleanup(patcher.stop)
		sys.modules.pop("retail_store.pos.address", None)
		self.display = importlib.import_module("retail_store.pos.address").get_address_display

	def test_only_company_addresses_skip_the_standard_check(self):
		self.assertEqual(self.display("Shop"), "shown")
		self.assertEqual(self.display("Ann"), "standard")
		self.assertEqual(self.display("Shared"), "standard")
		self.assertEqual(self.display({"city": "Calgary"}), "standard")

	def test_the_companys_default_address_is_shown_even_if_shared(self):
		self.default = "Shared"
		self.assertEqual(self.display("Shared"), "shown")

	def test_people_without_till_rights_get_the_standard_check(self):
		self.may_sell = False
		self.assertEqual(self.display("Shop"), "standard")


if __name__ == "__main__":
	unittest.main()
