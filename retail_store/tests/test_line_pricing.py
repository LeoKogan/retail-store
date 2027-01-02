"""Mocked server tests for register line prices, discounts and audit records."""

import json
import os
import shutil
import subprocess
import sys
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

try:
	import frappe
except ImportError as error:
	raise unittest.SkipTest("needs a bench") from error


class Row(dict):
	def __getattr__(self, key):
		return self.get(key)

	def __setattr__(self, key, value):
		self[key] = value

	def set(self, key, value):
		self[key] = value


class Doc(Row):
	def __getattribute__(self, key):
		if key == "items":
			return dict.get(self, "items")
		return super().__getattribute__(key)

	def append(self, field, values):
		row = Row(values)
		row.flags = Row()
		self.setdefault(field, []).append(row)
		return row

	def set_missing_values(self):
		for item in self.items:
			catalog = PRICES[item.item_code]
			item.item_name = item.item_code
			if catalog:
				item.price_list_rate = catalog
			if not item.rate:
				item.rate = catalog

	def calculate_taxes_and_totals(self):
		total = sum(float(i.rate or 0) * i.qty for i in self.items)
		percent = float(self.additional_discount_percentage or 0)
		if percent:
			self.discount_amount = round(total * percent / 100, 2)
		discount = float(self.discount_amount or 0)
		for item in self.items:
			item.amount = round(float(item.rate or 0) * item.qty, 2)
			item.distributed_discount_amount = round(discount * item.amount / total, 2) if total else 0
			item.net_amount = item.amount - item.distributed_discount_amount
		self.net_total = round(total - discount, 2)
		self.total_taxes_and_charges = round(self.net_total * .05, 2)
		self.grand_total = round(self.net_total + self.total_taxes_and_charges, 2)


PRICES = {"MISC": 0, "TOTE": 40, "MUG": 20}


def new_doc(doctype):
	return Doc(
		doctype=doctype, items=[], taxes=[], payments=[], flags=Row(), docstatus=0,
		meta=SimpleNamespace(has_field=lambda f: True, get_field=lambda f: True),
	)


class TestLinePricing(unittest.TestCase):
	def setUp(self):
		from retail_store.pos import close_preview, discounts, line_pricing, register, register_discounts

		self.register = register
		self.lines = line_pricing
		self.discounts = discounts
		self.close = close_preview
		self.log = register_discounts
		self.limit = 25
		self.profile = Row(
			name="Register", company="Company", customer="Walk-in", currency="CAD",
			selling_price_list="Standard Selling", warehouse="Store", payments=[],
		)
		db = MagicMock()
		db.get_value.side_effect = self.get_value
		db.exists.return_value = True
		meta = SimpleNamespace(has_field=lambda f: True)
		for target, name, value in [
			(frappe, "db", db),
			(frappe, "session", SimpleNamespace(user="cashier@example.com")),
			(frappe, "new_doc", new_doc),
			(frappe, "get_meta", lambda *a: meta),
			(frappe, "get_cached_value", lambda *a: "CAD"),
			(frappe, "escape_html", lambda s: s),
		]:
			self.add(patch.object(target, name, value, create=True))
		self.add(patch.object(frappe.utils, "escape_html", lambda s: s, create=True))
		self.throw = self.add(patch.object(frappe, "throw", side_effect=self.fail_with, create=True))
		# Rounding reads System Settings, which these mocks don't have.
		self.add(patch("frappe.utils.data.rounded", lambda n, p=0, *a, **k: round(n, p)))
		self.add(patch("frappe.utils.data.get_system_timezone", return_value="UTC"))
		self.add(patch.object(register, "_profile_doc", return_value=self.profile))
		self.add(patch.object(register, "_set_payments"))
		self.promotion = None  # the Pricing Rule of the cart
		self.add(patch.object(frappe, "get_cached_doc", lambda *a: self.promotion, create=True))
		self.add(patch.object(register, "apply_cash_rounding"))
		self.add(patch.object(discounts, "get_discount_limit", side_effect=lambda *a: self.limit))
		self.add(patch.dict(register.validate_discount.__globals__, {"get_discount_limit": lambda *a: self.limit}))
		pricing = types.ModuleType("erpnext.accounts.doctype.pricing_rule.utils")
		pricing.apply_pricing_rule_on_transaction = lambda doc: None
		pricing.filter_pricing_rule_based_on_condition = lambda rules, doc=None: rules
		self.pricing = pricing
		self.add(patch.dict(sys.modules, {"erpnext.accounts.doctype.pricing_rule.utils": pricing}))

	def add(self, p):
		value = p.start()
		self.addCleanup(p.stop)
		return value

	@staticmethod
	def fail_with(message, *args, **kwargs):
		raise ValueError(message)

	def get_value(self, doctype, name, field=None, **kwargs):
		if doctype == "Item Price":
			code = name["item_code"]
			return PRICES[code] or None
		if doctype == "Item":
			return 0
		if doctype == "Customer":
			return "All"
		if doctype == "Coupon Code" and field == "name":
			return "Save Coupon"
		return None

	def cart(self, rows=None, **kwargs):
		data = {"pos_profile": "Register", "items": rows if rows is not None else [
			{"item_code": "MISC", "qty": 2, "rate": 30, "line_edited": 1,
			 "line_discount_type": "%", "discount_percentage": 10},
			{"item_code": "TOTE", "qty": 1, "rate": 40, "line_edited": 1,
			 "line_discount_type": "$", "discount_amount": 4},
		]}
		data.update(kwargs)
		return data

	def build(self, data=None):
		return self.register._build_invoice(data or self.cart())

	def test_line_discounts_use_standard_fields_and_whole_sale_discount(self):
		doc = self.build(self.cart(additional_discount_percentage=10))
		self.assertEqual(len(doc.items), 2)
		misc, tote = doc.items
		self.assertEqual((misc.price_list_rate, misc.discount_percentage, misc.discount_amount, misc.rate), (30, 10, 3, 27))
		self.assertEqual((tote.price_list_rate, tote.discount_percentage, tote.discount_amount, tote.rate), (40, 0, 4, 36))
		self.assertEqual(doc.additional_discount_percentage, 10)
		self.assertEqual(doc.discount_amount, 9)
		self.assertEqual(doc.net_total, 81)
		payload = self.register._invoice_payload(doc)
		self.assertEqual(payload["items"][1]["discount_amount"], 4)

	def test_regular_item_cannot_replace_list_price(self):
		doc = self.build(self.cart([{"item_code": "TOTE", "qty": 1, "rate": 1,
			"price_list_rate": 1, "line_edited": 1, "discount_percentage": 10}]))
		self.assertEqual(doc.items[0].price_list_rate, 40)
		self.assertEqual(doc.items[0].rate, 36)

	def test_combined_discounts_respect_role_limit(self):
		with self.assertRaises(Exception):
			self.build(self.cart([{"item_code": "TOTE", "qty": 1, "rate": 40,
				"line_edited": 1, "discount_percentage": 20}], additional_discount_percentage=10))
		with self.assertRaises(Exception):
			self.build(self.cart([{"item_code": "TOTE", "qty": 1, "rate": 40,
				"line_edited": 1, "line_discount_type": "$", "discount_amount": 8}], discount_amount=4))
		self.limit = 50
		doc = self.build(self.cart([{"item_code": "TOTE", "qty": 1, "rate": 40,
			"line_edited": 1, "discount_percentage": 20}], additional_discount_percentage=10))
		self.assertEqual(doc.items[0].rate, 32)

	def test_promotion_does_not_count_toward_limit(self):
		def promotion(doc):
			item = doc.items[0]
			item.pricing_rules = '["PROMO"]'
			item.discount_percentage = 30
			item.discount_amount = 12
			item.rate = 28
		self.pricing.apply_pricing_rule_on_transaction = promotion
		doc = self.build(self.cart([{"item_code": "TOTE", "qty": 1, "rate": 40,
			"line_edited": 1, "discount_percentage": 10}]))
		self.assertEqual(doc.items[0].discount_percentage, 30)
		with self.assertRaises(Exception):
			self.build(self.cart([{"item_code": "TOTE", "qty": 1, "rate": 40,
				"line_edited": 1, "discount_percentage": 30}]))

	def test_invalid_discounts_and_prices_are_rejected(self):
		for values in [
			{"discount_percentage": -1}, {"discount_percentage": 101},
			{"line_discount_type": "$", "discount_amount": 100},
			{"discount_percentage": "nan"}, {"discount_percentage": "abc"},
			{"rate": -5},
		]:
			row = {"item_code": "MISC", "qty": 1, "rate": 20, "line_edited": 1}
			row.update(values)
			with self.subTest(values=values), self.assertRaises(Exception):
				self.build(self.cart([row]))

	def test_zero_price_can_be_previewed_but_not_submitted(self):
		for row in [
			{"item_code": "MISC", "qty": 1, "rate": 0},
			{"item_code": "TOTE", "qty": 1, "rate": 40, "line_edited": 1, "discount_percentage": 100},
		]:
			self.limit = 100
			data = self.cart([row])
			doc = self.build(data)
			self.assertEqual(doc.items[0].rate, 0)
			with patch.object(self.register, "require_till"), \
				 patch.object(self.register, "_need_shift"), \
				 patch.object(self.register, "parse_json", side_effect=lambda v, d=None: v):
				with self.assertRaises(Exception) as error:
					self.register.submit_sale(cart=data)
				self.assertIn("greater than 0", str(error.exception))
				with patch.object(self.register, "is_walk_in_customer", return_value=False):
					with self.assertRaises(Exception) as error:
						self.register.submit_sale(cart=dict(data, customer="Named"), on_account=1)
					self.assertIn("greater than 0", str(error.exception))

	def test_unmarked_discounts_count_as_given_by_hand(self):
		"""A changed page can't hide a discount from the role limit."""
		tote = {"item_code": "TOTE", "qty": 1, "rate": 40}
		for cart in (
			self.cart([{**tote, "rate": 1}]),
			self.cart([{**tote, "discount_percentage": 60}]),
			self.cart([tote], pricing_rule="PROMO", additional_discount_percentage=60),
			self.cart([tote], coupon_code="SAVE", discount_amount=30),
		):
			self.promotion = Row(name="PROMO", apply_on="Transaction", discount_percentage=30, discount_amount=0)
			with patch.object(self.log, "validate_selected_discount"), self.assertRaises(ValueError):
				self.build(cart)
		with patch.object(self.log, "validate_selected_discount"):
			doc = self.build(self.cart([tote], pricing_rule="PROMO", additional_discount_percentage=30))
		self.assertEqual(doc.net_total, 28)

	def test_free_promotional_items_are_allowed(self):
		self.lines.require_item_prices(Row(items=[Row(item_code="GIFT", qty=1, rate=0, is_free_item=1)]))

	def test_line_discounts_record_cashier(self):
		data = self.cart(discount_amount=3)
		doc = self.build(data)
		log = json.loads(doc.retail_discount_log)
		self.assertEqual([e["source"] for e in log], ["manual", "manual_line", "manual_line"])
		self.assertEqual([e["user"] for e in log], ["cashier@example.com"] * 3)
		self.assertEqual([e["discount_amount"] for e in log[1:]], [6, 4])
		self.assertEqual(doc.retail_discount_applied_by, "cashier@example.com")

		# Sending a previous log back must not duplicate line entries.
		data["discount_log"] = log
		again = self.build(data)
		self.assertEqual(len([e for e in json.loads(again.retail_discount_log) if e["source"] == "manual_line"]), 2)

	def test_line_discount_is_logged_alongside_coupon(self):
		self.promotion = Row(name="PROMO", discount_percentage=0, discount_amount=0)
		data = self.cart(coupon_code="SAVE")
		with patch.object(self.log, "validate_selected_discount"):
			doc = self.build(data)
		self.assertEqual(len(json.loads(doc.retail_discount_log)), 2)
		self.assertEqual(doc.retail_discount_applied_by, "cashier@example.com")

	def test_entering_open_price_is_not_a_discount(self):
		doc = self.build(self.cart([{"item_code": "MISC", "qty": 1, "rate": 25, "line_edited": 1}]))
		self.assertEqual(doc.items[0].rate, 25)
		self.assertFalse(doc.retail_discount_log)

	def test_restore_before_save(self):
		doc = self.build()
		doc.items[0].rate = 0
		doc.items[0].price_list_rate = 0
		self.lines.restore_line_prices(doc)
		self.assertEqual((doc.items[0].price_list_rate, doc.items[0].rate), (30, 27))

	def test_close_counts_line_and_sale_discounts_for_applying_cashier(self):
		data = self.cart(discount_amount=3)
		data["items"][1]["line_discount_applied_by"] = "other@example.com"
		doc = self.build(data)
		invoice = Row(name="SALE", owner="cashier@example.com", discount_amount=doc.discount_amount,
			retail_discount_log=doc.retail_discount_log, retail_discount_applied_by=doc.retail_discount_applied_by)
		items = [Row(dict(item), parent="SALE") for item in doc.items]

		def get_all(doctype, **kwargs):
			return items if doctype.endswith(" Item") else [invoice]

		with patch.object(self.close, "session_invoices", return_value=["SALE"]), \
			 patch.object(frappe, "get_all", side_effect=get_all, create=True), \
			 patch.object(frappe.utils, "get_fullname", side_effect=lambda u: u, create=True):
			rows = {r["cashier"]: r for r in self.close.discounts_by_cashier(Row(name="OPEN-1"))}
		self.assertEqual(rows["cashier@example.com"]["discount_total"], 9)
		self.assertEqual(rows["cashier@example.com"]["item_discounts"], 6)
		self.assertEqual(rows["other@example.com"]["discount_total"], 4)

	def test_frontend(self):
		node = shutil.which("node")
		if not node:
			self.skipTest("Node.js is required for the frontend test")
		result = subprocess.run(
			[node, str(Path(__file__).with_name("test_line_pricing_register.js"))],
			env=dict(os.environ), capture_output=True, text=True, timeout=30,
		)
		self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
