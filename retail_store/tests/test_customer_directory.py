import re
import unittest

from retail_store.customer_directory import (
	DEFAULT_SOURCES,
	SORT_FIELDS,
	build_query,
	format_phone,
	normalize_params,
)


class TestPhoneFormatter(unittest.TestCase):
	def test_north_american_numbers(self):
		for value in (
			"4035551234",
			"14035551234",
			"+14035551234",
			"+1 (403) 555-1234",
			"+1-403-555-1234",
			"(403)5551234",
			"403.555.1234",
			"  403 555 1234  ",
			"1 403 555 1234",
			4035551234,
			4035551234.0,
			"4035551234.0",
		):
			with self.subTest(value=value):
				self.assertEqual(
					format_phone(value),
					{"display": "(403) 555-1234", "href": "tel:+14035551234"},
				)

	def test_international_numbers_are_kept(self):
		self.assertEqual(
			format_phone(" +44 20 7946 0958 "),
			{"display": "+44 20 7946 0958", "href": "tel:+442079460958"},
		)
		self.assertEqual(
			format_phone("+33 1 42 68 53 00"),
			{"display": "+33 1 42 68 53 00", "href": "tel:+33142685300"},
		)

	def test_extensions(self):
		for value in (
			"4035551234 ext. 12",
			"403-555-1234 ext 12",
			"4035551234 EXT12",
			"4035551234 x12",
			"+1 403 555 1234 extension 12",
			"4035551234;ext=12",
			"(403) 555-1234 #12",
		):
			with self.subTest(value=value):
				self.assertEqual(
					format_phone(value),
					{"display": "(403) 555-1234 ext. 12", "href": "tel:+14035551234;ext=12"},
				)
		self.assertEqual(
			format_phone("+44 20 7946 0958 x7"),
			{"display": "+44 20 7946 0958 ext. 7", "href": "tel:+442079460958;ext=7"},
		)

	def test_empty_values(self):
		for value in (None, "", "   ", "None", "null", "nan", float("nan")):
			with self.subTest(value=value):
				self.assertEqual(format_phone(value), {"display": "", "href": ""})

	def test_unrecognized_values_are_not_dialable(self):
		for value in ("5551234", "403555123", "4035551234 / 4035555678", "<script>alert(1)</script>", "+1403"):
			with self.subTest(value=value):
				self.assertEqual(format_phone(value), {"display": value, "href": ""})


class TestCustomerQuery(unittest.TestCase):
	def assert_bound(self, query):
		for sql in (query["sql"], query["count_sql"]):
			used = set(re.findall(r"%\((\w+)\)s", sql))
			self.assertLessEqual(used, set(query["values"]))

	def test_defaults_and_pagination(self):
		q = build_query({"page": "3", "page_size": "25"})
		self.assertIn("ORDER BY", q["sql"])
		self.assertIn("d.customer_name ASC, d.name ASC", q["sql"])
		self.assertEqual(q["values"][q["limit_key"]], 25)
		self.assertEqual(q["values"][q["offset_key"]], 50)
		self.assert_bound(q)

	def test_sort_whitelist(self):
		for key, expression in SORT_FIELDS.items():
			with self.subTest(key=key):
				q = build_query({"sort": key, "dir": "desc"})
				self.assertIn(f"{expression} DESC, d.name ASC", q["sql"])
		attack = "name; DROP TABLE tabCustomer --"
		q = build_query({"sort": attack, "dir": "desc; --"})
		self.assertIn("d.customer_name ASC, d.name ASC", q["sql"])
		self.assertNotIn(attack, q["sql"])
		self.assertEqual(q["params"]["sort"], "name")

	def test_invalid_pagination_falls_back(self):
		p = normalize_params({"page": "-4", "page_size": "100000"})
		self.assertEqual((p["page"], p["page_size"]), (1, 50))
		self.assertEqual(normalize_params({"page": "abc"})["page"], 1)

	def test_phone_search_uses_digits(self):
		for text in ("(403) 555-1234", "+1 403-555-1234", "403.555.1234", "14035551234", "4035551234 ext. 12"):
			with self.subTest(text=text):
				q = build_query({"q": text})
				self.assertIn("%4035551234%", q["values"].values())
				self.assertIn("REGEXP_REPLACE", q["sql"])
				self.assert_bound(q)

	def test_text_and_email_search(self):
		q = build_query({"q": "person123@example.com"})
		self.assertIn("d.email_id LIKE", q["sql"])
		self.assertIn("d.customer_name LIKE", q["sql"])
		self.assertIn("%person123@example.com%", q["values"].values())
		self.assertNotIn("%123%", q["values"].values())
		self.assertNotIn("person123@example.com", q["sql"])

	def test_search_wildcards_are_literal(self):
		q = build_query({"q": "50%_!"})
		self.assertIn("%50!%!_!!%", q["values"].values())

	def test_filters_are_parameterized(self):
		filters = {
			"customer_group": "Individual' OR 1=1 --",
			"territory": "Canada",
			"province": "Alberta",
			"has_email": "yes",
			"has_phone": "no",
			"created_from": "2026-01-01",
			"created_to": "2026-01-31",
			"last_purchase_from": "2026-02-01",
			"last_purchase_to": "2026-02-28",
		}
		q = build_query(filters)
		for column in ("d.customer_group", "d.territory", "d.province"):
			self.assertRegex(q["sql"], re.escape(column) + r" = %\(\w+\)s")
		self.assertIn("(d.email_id IS NOT NULL AND d.email_id != '')", q["sql"])
		self.assertIn("(d.phone IS NULL OR d.phone = '')", q["sql"])
		for value in (
			filters["customer_group"], "Canada", "Alberta", "2026-01-01", "2026-02-01", "2026-02-28",
		):
			self.assertIn(value, q["values"].values())
		self.assertNotIn(filters["customer_group"], q["sql"])
		self.assertNotIn("'Alberta'", q["sql"])
		self.assert_bound(q)

	def test_invalid_filters_are_ignored(self):
		p = normalize_params({
			"has_email": "maybe",
			"has_phone": ["yes"],
			"created_from": "2026-02-30",
			"created_to": "yesterday",
		})
		self.assertEqual((p["has_email"], p["has_phone"], p["created_from"], p["created_to"]), ("", "", "", ""))

	def test_unreadable_related_records_are_excluded(self):
		sources = {key: None for key in DEFAULT_SOURCES}
		q = build_query(
			{"sort": "last_purchase", "last_purchase_from": "2026-01-01", "q": "403"},
			sources,
		)
		for table in ("tabContact", "tabAddress", "tabSales Invoice", "tabPOS Invoice"):
			self.assertNotIn(table, q["sql"])
		self.assertIn("1 = 0", q["sql"])
		self.assertEqual(q["params"]["sort"], "name")

	def test_related_permission_queries_are_applied(self):
		sources = dict(DEFAULT_SOURCES)
		sources["Address"] = "SELECT name FROM restricted_addresses"
		q = build_query({}, sources)
		self.assertIn("a.name IN (SELECT name FROM restricted_addresses)", q["sql"])
