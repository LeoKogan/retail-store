"""Supplier catalog tests. Changes are rolled back after each test.

bench --site <site> run-tests --app retail_store --module retail_store.tests.test_catalog_suppliers
"""

import unittest
import uuid
from unittest.mock import patch

try:
	import frappe
except ImportError as error:
	raise unittest.SkipTest("needs a bench") from error


class TestCatalogSuppliers(unittest.TestCase):
	def setUp(self):
		if not getattr(getattr(frappe, "local", None), "db", None):
			self.skipTest("needs a connected Frappe site")
		frappe.set_user("Administrator")
		self.prefix = "ZZ-SUP-" + uuid.uuid4().hex[:10]
		self.group = frappe.db.get_value("Supplier Group", {"is_group": 0}, "name")
		from retail_store.pos.catalog_suppliers import search_suppliers

		self.search = search_suppliers

		self.a = self.make_supplier("A")
		self.b = self.make_supplier("B")
		self.c = self.make_supplier("C", disabled=1)

		# A has a primary contact with multiple email addresses and phone numbers.
		self.contact_a = self.make_contact(
			self.a, "Zoe", "Primary",
			emails=["zoe@example.com", "second@example.com"],
			phones=["604-555-0101", "403-555-0202"],
		)
		frappe.db.set_value("Supplier", self.a, "supplier_primary_contact", self.contact_a)

		# B is linked only through Dynamic Link.
		self.contact_b = self.make_contact(self.b, "Alice", "Linked", emails=["alice@example.com"])

		# A company-only contact must not appear as a person's name.
		self.make_contact(self.c, "", "", phones=["780-555-0303"])

	def tearDown(self):
		frappe.set_user("Administrator")
		frappe.db.rollback()

	def make_supplier(self, suffix, disabled=0):
		doc = frappe.get_doc({
			"doctype": "Supplier",
			"supplier_name": self.prefix + " " + suffix,
			"supplier_group": self.group,
			"supplier_type": "Company",
			"disabled": disabled,
		}).insert(ignore_permissions=True)
		return doc.name

	def make_contact(self, supplier, first, last, emails=(), phones=()):
		doc = frappe.get_doc({
			"doctype": "Contact",
			"first_name": first,
			"last_name": last,
			"company_name": supplier,
			"is_primary_contact": 1,
			"email_ids": [{"email_id": e, "is_primary": int(i == 0)} for i, e in enumerate(emails)],
			"phone_nos": [
				{"phone": p, "is_primary_phone": int(i == 0), "is_primary_mobile_no": int(i == 1)}
				for i, p in enumerate(phones)
			],
			"links": [{"link_doctype": "Supplier", "link_name": supplier}],
		}).insert(ignore_permissions=True)
		return doc.name

	def listing(self, **kwargs):
		filters = {"search": self.prefix}
		filters.update(kwargs.pop("filters", {}))
		return self.search(filters=filters, **kwargs)

	def names(self, **kwargs):
		return [r.name for r in self.listing(**kwargs)["rows"]]

	def test_displays_primary_and_dynamic_link_contacts(self):
		data = self.listing()
		self.assertEqual(data["total"], 3)
		rows = {r.name: r for r in data["rows"]}
		self.assertEqual(rows[self.a].contact_name, "Zoe Primary")
		self.assertEqual(rows[self.a].email, "zoe@example.com")
		self.assertEqual(set(rows[self.a].emails), {"zoe@example.com", "second@example.com"})
		self.assertEqual(set(rows[self.a].phones), {"604-555-0101", "403-555-0202"})
		self.assertEqual(rows[self.b].contact_name, "Alice Linked")
		self.assertEqual(rows[self.c].contact_name, "")

	def test_search_matches_supplier_contact_email_and_all_phones(self):
		for term, expected in [
			(self.prefix + " A", self.a),
			("Zoe Primary", self.a),
			("second@example.com", self.a),
			("403-555-0202", self.a),
			("4035550202", self.a),
			("Alice Linked", self.b),
		]:
			data = self.search(filters={"search": term, "supplier_group": self.group}, limit=100)
			self.assertIn(expected, [r.name for r in data["rows"]], term)
		self.assertEqual(self.search(filters={"search": self.prefix + "%"})["total"], 0)
		self.assertEqual(self.search(filters={"search": self.prefix.replace("-", "_")})["total"], 0)

	def test_filters(self):
		self.assertEqual(self.names(filters={"has_email": "yes"}), [self.a, self.b])
		self.assertEqual(self.names(filters={"has_email": "no"}), [self.c])
		self.assertEqual(self.names(filters={"has_phone": "yes"}), [self.a, self.c])
		self.assertEqual(self.names(filters={"has_phone": "no"}), [self.b])
		self.assertEqual(self.names(filters={"has_contact": "no"}), [self.c])
		self.assertEqual(self.names(filters={"status": "disabled"}), [self.c])
		self.assertEqual(self.names(filters={"status": "enabled"}), [self.a, self.b])
		self.assertEqual(self.names(filters={"supplier_group": self.group, "supplier_type": "Company"}), [self.a, self.b, self.c])
		self.assertEqual(self.names(filters={"supplier_type": "Individual"}), [])

	def test_sorting_and_paging(self):
		self.assertEqual(self.names(sort_by="supplier_name", sort_order="desc"), [self.c, self.b, self.a])
		self.assertEqual(self.names(sort_by="contact_name"), [self.b, self.a, self.c])
		self.assertEqual(self.names(sort_by="contact_name", sort_order="desc"), [self.a, self.b, self.c])
		self.assertEqual(self.names(sort_by="email"), [self.b, self.a, self.c])
		first = self.listing(limit=2)
		second = self.listing(start=2, limit=2)
		self.assertEqual([r.name for r in first["rows"]], [self.a, self.b])
		self.assertEqual([r.name for r in second["rows"]], [self.c])
		self.assertEqual(second["total"], 3)
		self.assertEqual(self.listing(start=200, limit=2)["start"], 2)

	def test_product_counts_include_both_links_without_duplicates(self):
		company = frappe.db.get_single_value("Global Defaults", "default_company") or frappe.db.get_value("Company", {}, "name")
		for i in range(2):
			item = frappe.get_doc({
				"doctype": "Item",
				"item_code": f"{self.prefix}-{i}",
				"item_name": f"{self.prefix}-{i}",
				"item_group": "All Item Groups",
				"stock_uom": "Nos",
				"is_stock_item": 0,
			}).insert(ignore_permissions=True)
			# Insert child rows directly to exercise both standard supplier links.
			frappe.get_doc({
				"doctype": "Item Default", "parent": item.name, "parenttype": "Item",
				"parentfield": "item_defaults", "idx": 99, "company": company,
				"default_supplier": self.b,
			}).db_insert()
			frappe.get_doc({
				"doctype": "Item Supplier", "parent": item.name, "parenttype": "Item",
				"parentfield": "supplier_items", "idx": 99, "supplier": self.b,
			}).db_insert()
		rows = self.listing(sort_by="product_count", sort_order="desc")["rows"]
		self.assertEqual(rows[0].name, self.b)
		self.assertEqual(rows[0].product_count, 2)
		self.assertEqual(self.names(filters={"has_products": "yes"}), [self.b])

	def test_rejects_invalid_sort_and_filters(self):
		for kwargs in [
			{"sort_by": "name; drop table tabSupplier"},
			{"sort_order": "sideways"},
			{"filters": {"has_email": "maybe"}},
			{"filters": {"unknown": "x"}},
			{"limit": 0},
		]:
			with self.assertRaises(frappe.ValidationError):
				self.listing(**kwargs)

	def test_guest_is_denied(self):
		frappe.set_user("Guest")
		with self.assertRaises(frappe.PermissionError):
			self.listing()

	def test_contact_data_is_not_exposed_without_permission(self):
		original = frappe.has_permission

		def permission(doctype=None, *args, **kwargs):
			if doctype == "Contact":
				return False
			return original(doctype, *args, **kwargs)

		with patch("frappe.has_permission", side_effect=permission):
			data = self.listing()
			self.assertFalse(data["contacts_visible"])
			for row in data["rows"]:
				self.assertEqual(row.contact_name, "")
				self.assertEqual(row.emails, [])
				self.assertEqual(row.phones, [])
			self.assertEqual(self.names(filters={"has_email": "yes"}), [])
			self.assertEqual(self.search(filters={"search": self.prefix + " A", "has_phone": "yes"})["total"], 0)

	def test_hidden_contacts_cannot_be_searched(self):
		from retail_store.pos import catalog_suppliers

		original = catalog_suppliers._permitted

		def permitted(doctype):
			query = original(doctype)
			if doctype == "Contact":
				return f"SELECT name FROM ({query}) allowed_contacts WHERE name <> " + frappe.db.escape(self.contact_a, percent=False)
			return query

		with patch.object(catalog_suppliers, "_permitted", side_effect=permitted):
			rows = {r.name: r for r in self.listing()["rows"]}
			self.assertEqual(rows[self.a].contact_name, "")
			self.assertEqual(rows[self.a].emails, [])
			self.assertEqual(self.search(filters={"search": "second@example.com"})["total"], 0)


class TestCatalogSupplierConsignorGroup(unittest.TestCase):
	"""Consignor Suppliers are hidden unless 'Show consignors' or the Consignor group is chosen."""

	def setUp(self):
		if not getattr(getattr(frappe, "local", None), "db", None):
			self.skipTest("needs a connected Frappe site")
		frappe.set_user("Administrator")
		self.prefix = "ZZ-CSG-" + uuid.uuid4().hex[:10]
		from retail_store.pos.catalog_suppliers import search_suppliers

		self.search = search_suppliers
		for group in ("Wholesale", "Consignor"):
			if not frappe.db.exists("Supplier Group", group):
				frappe.get_doc({
					"doctype": "Supplier Group", "supplier_group_name": group,
					"parent_supplier_group": "All Supplier Groups", "is_group": 0,
				}).insert(ignore_permissions=True)
		self.wholesale = self.make_supplier("W", "Wholesale")
		self.consignor_a = self.make_supplier("CA", "Consignor")
		self.consignor_b = self.make_supplier("CB", "Consignor")

	def tearDown(self):
		frappe.set_user("Administrator")
		frappe.db.rollback()

	def make_supplier(self, suffix, group):
		return frappe.get_doc({
			"doctype": "Supplier", "supplier_name": self.prefix + " " + suffix,
			"supplier_group": group, "supplier_type": "Company",
		}).insert(ignore_permissions=True).name

	def names(self, **filters):
		data = self.search(filters={"search": self.prefix, **filters}, limit=100)
		return sorted(r.name for r in data["rows"]), data["total"]

	def test_consignors_hidden_by_default(self):
		self.assertEqual(self.names(), ([self.wholesale], 1))
		self.assertEqual(self.names(show_consignors="no"), ([self.wholesale], 1))

	def test_show_consignors_includes_them(self):
		self.assertEqual(
			self.names(show_consignors="yes"),
			(sorted([self.wholesale, self.consignor_a, self.consignor_b]), 3),
		)

	def test_choosing_consignor_group_shows_them(self):
		self.assertEqual(self.names(supplier_group="Consignor"), (sorted([self.consignor_a, self.consignor_b]), 2))
		self.assertEqual(self.names(supplier_group="Wholesale"), ([self.wholesale], 1))

	def test_hidden_consignors_do_not_fill_pages(self):
		# Paging counts only visible suppliers: page size 1 returns the wholesale supplier.
		data = self.search(filters={"search": self.prefix}, limit=1, sort_by="supplier_name")
		self.assertEqual([r.name for r in data["rows"]], [self.wholesale])
		self.assertEqual(data["total"], 1)

	def test_invalid_show_consignors_is_rejected(self):
		with self.assertRaises(frappe.ValidationError):
			self.search(filters={"show_consignors": "maybe"})
