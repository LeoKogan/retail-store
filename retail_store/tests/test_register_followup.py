"""Mocked tests for register discount display, messages and daily close."""

import ast
import json
import os
import re
import shutil
import subprocess
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

try:
	import frappe
except ImportError as error:
	raise unittest.SkipTest("needs a bench") from error

ROOT = Path(__file__).resolve().parents[1]


class Row(dict):
	def __getattr__(self, key):
		return self.get(key)


class Doc(Row):
	def __getattribute__(self, key):
		if key == "items":
			return dict.get(self, "items")
		return super().__getattribute__(key)


def invoice(**changes):
	doc = Doc(
		name=None, items=[
			Row(item_code="TOTE", item_name="Tote", qty=1, rate=31.60, price_list_rate=40,
				discount_percentage=21, amount=31.60, net_amount=28.44,
				distributed_discount_amount=3.16)
		],
		taxes=[Row(description="GST", rate=5, tax_amount=1.58, tax_amount_after_discount_amount=1.42)],
		payments=[], net_total=28.44, total_taxes_and_charges=1.42, grand_total=29.86,
		discount_amount=3.32, additional_discount_percentage=10, apply_discount_on="Grand Total",
	)
	doc.update(changes)
	return doc


class TestRegisterFollowup(unittest.TestCase):
	def setUp(self):
		# Rounding reads System Settings, which these mocks don't have.
		rounding = patch("frappe.utils.data.rounded", lambda n, p=0, *a, **k: round(n, p))
		rounding.start()
		self.addCleanup(rounding.stop)

	def payload(self, doc):
		from retail_store.pos import register
		return register._invoice_payload(doc)

	def test_grand_total_discount_displays_pretax_discount_and_reduced_tax(self):
		doc = invoice()
		first = self.payload(doc)
		second = self.payload(doc)
		for p in (first, second):
			self.assertEqual(p["display_discount_amount"], 3.16)
			self.assertEqual(p["taxes"][0]["tax_amount"], 1.42)
			self.assertEqual(p["grand_total"], 29.86)
			# Saved carts still restore the discount ERPNext stored.
			self.assertEqual(p["discount_amount"], 3.32)
		self.assertEqual(doc.taxes[0].tax_amount, 1.58)
		self.assertEqual(doc.discount_amount, 3.32)

	def test_other_discount_types_keep_existing_display(self):
		doc = invoice(discount_amount=3.16, apply_discount_on="Net Total",
			taxes=[Row(description="GST", rate=5, tax_amount=1.42, tax_amount_after_discount_amount=1.42)])
		p = self.payload(doc)
		self.assertEqual((p["display_discount_amount"], p["taxes"][0]["tax_amount"]), (3.16, 1.42))

		p = self.payload(invoice(is_cash_or_non_trade_discount=1))
		self.assertEqual((p["display_discount_amount"], p["taxes"][0]["tax_amount"]), (3.32, 1.58))

		p = self.payload(invoice(discount_amount=0))
		self.assertEqual((p["display_discount_amount"], p["taxes"][0]["tax_amount"]), (0, 1.58))

	def test_inclusive_tax_and_full_discount(self):
		doc = invoice()
		doc.taxes[0]["included_in_print_rate"] = 1
		doc.items[0]["amount"] = 31.60
		doc.items[0]["distributed_discount_amount"] = 3.01
		self.assertEqual(self.payload(doc)["display_discount_amount"], 3.01)

		doc = invoice(net_total=0, grand_total=0, discount_amount=33.18)
		doc.taxes[0]["tax_amount_after_discount_amount"] = 0
		p = self.payload(doc)
		self.assertEqual((p["display_discount_amount"], p["taxes"][0]["tax_amount"]), (31.60, 0))

	def test_manager_message_depends_on_role(self):
		from retail_store.pos import discounts
		frappe = discounts.frappe
		db = MagicMock()
		settings = {"max_discount_employee": 25, "max_discount_manager": 50}
		db.get_single_value.side_effect = lambda dt, field: settings.get(field)
		db.get_values.side_effect = lambda dt, filters, *a, **k: (
			((settings[filters["field"]],),) if filters.get("field") in settings else ()
		)
		roles = []
		with patch.object(frappe, "db", db, create=True), \
			patch.object(frappe, "session", SimpleNamespace(user="user@example.com"), create=True), \
			patch.object(frappe, "get_roles", side_effect=lambda user: roles, create=True), \
			patch.object(frappe, "get_meta", return_value=SimpleNamespace(has_field=lambda f: True), create=True):
			roles[:] = ["Sales Associate"]
			self.assertTrue(discounts.manager_can_give_larger_discount())
			self.assertIn("A manager is needed", discounts.discount_limit_message(25, "promotion"))
			roles[:] = ["Store Manager"]
			self.assertIsNone(discounts.get_discount_limit())
			self.assertFalse(discounts.manager_can_give_larger_discount())
			roles[:] = ["Sales Store Manager"]
			self.assertEqual(discounts.get_discount_limit(), 25)
			self.assertTrue(discounts.manager_can_give_larger_discount())
			roles[:] = ["System Manager"]
			self.assertFalse(discounts.manager_can_give_larger_discount())
			roles[:] = ["Sales Associate"]
			settings["max_discount_employee"] = 50
			self.assertTrue(discounts.manager_can_give_larger_discount())

	def test_close_lists_only_open_price_session_sales(self):
		from retail_store.pos import close_preview, gift_card_sales
		for doctype in ("Sales Invoice",):
			with self.subTest(doctype=doctype):
				invoices = [
					Row(name="S1", owner="a@example.com", posting_date="2026-12-29", posting_time="10:00:00", docstatus=1, is_return=0),
					Row(name="S2", owner="b@example.com", posting_date="2026-12-29", posting_time="10:05:00", docstatus=1, is_return=0),
					Row(name="S3", owner="a@example.com", posting_date="2026-12-29", posting_time="10:10:00", docstatus=1, is_return=0),
					Row(name="R1", owner="a@example.com", posting_date="2026-12-29", posting_time="10:15:00", docstatus=1, is_return=1),
					Row(name="D1", owner="a@example.com", posting_date="2026-12-29", posting_time="10:20:00", docstatus=0, is_return=0),
					Row(name="OTHER", owner="a@example.com", posting_date="2026-12-28", posting_time="10:00:00", docstatus=1, is_return=0),
				]
				lines = [
					Row(parent="S1", item_code="MISC", item_name="Misc", qty=2, price_list_rate=20, rate=18, amount=36),
					Row(parent="S1", item_code="TOTE", item_name="Tote", qty=1, price_list_rate=40, rate=40, amount=40),
					Row(parent="S1", item_code="STANDARD", item_name="Standard", qty=1, price_list_rate=10, rate=10, amount=10),
					Row(parent="S2", item_code="MISC", item_name="Misc", qty=1, price_list_rate=12, rate=12, amount=12),
					Row(parent="S3", item_code="ZERO", item_name="Zero price", qty=1, price_list_rate=7, rate=7, amount=7),
					# A gift card's amount is typed in too, but it isn't an open-price sale.
					Row(parent="S3", item_code="GIFT-CARD", item_name="Gift Card", qty=1, price_list_rate=50, rate=50, amount=50),
					Row(parent="R1", item_code="MISC", item_name="Misc", qty=-1, price_list_rate=20, rate=20, amount=-20),
					Row(parent="D1", item_code="MISC", item_name="Misc", qty=1, price_list_rate=99, rate=99, amount=99),
					Row(parent="OTHER", item_code="MISC", item_name="Misc", qty=1, price_list_rate=88, rate=88, amount=88),
				]

				def get_all(dt, filters=None, **kwargs):
					self.assertIn(dt, (doctype, doctype + " Item"))
					if dt == doctype:
						return [i for i in invoices if i.name in filters["name"][1]
							and i.docstatus == filters["docstatus"] and i.is_return == filters["is_return"]]
					self.assertEqual(filters["parenttype"], doctype)
					return [i for i in lines if i.parent in filters["parent"][1]]

				def get_value(dt, filters, field, **kwargs):
					if dt == "POS Profile":
						self.assertEqual((filters, field), ("Register", "selling_price_list"))
						return "Store Prices"
					if dt == "Item Price":
						self.assertEqual(filters["price_list"], "Store Prices")
						self.assertEqual(filters["selling"], 1)
						return {"TOTE": 40, "ZERO": 0}.get(filters["item_code"])
					if dt == "Item":
						return 10 if filters == "STANDARD" else 0
					raise AssertionError(dt)

				db = MagicMock()
				db.get_value.side_effect = get_value
				with patch.object(close_preview, "session_invoices", return_value=["S1", "S2", "S3", "R1", "D1"]), \
					patch.object(gift_card_sales, "get_gift_card_item", return_value="GIFT-CARD"), \
					patch.object(frappe, "get_all", side_effect=get_all, create=True), \
					patch.object(frappe, "db", db, create=True), \
					patch.object(frappe.utils, "get_fullname", side_effect=lambda u: u.split("@")[0].upper(), create=True):
					groups = close_preview.open_price_sales_by_cashier(Row(name="OPEN", pos_profile="Register"))
					with patch.object(close_preview, "session_invoices", return_value=[]):
						self.assertEqual(close_preview.open_price_sales_by_cashier(Row(name="OPEN")), [])

				self.assertEqual([g["cashier_name"] for g in groups], ["A", "B"])
				a, b = groups
				self.assertEqual((a["count"], a["total"]), (2, 43))
				self.assertEqual(a["lines"][0], {
					"invoice": "S1", "posting_date": "2026-12-29", "posting_time": "10:00:00",
					"item_code": "MISC", "item_name": "Misc", "qty": 2.0, "price": 20.0, "amount": 36.0,
				})
				self.assertEqual((b["count"], b["total"]), (1, 12))

	def test_jinja_templates_use_registered_helper_names(self):
		hooks = ast.parse((ROOT / "hooks.py").read_text())
		registered = []
		for node in hooks.body:
			if isinstance(node, ast.Assign) and any(
				isinstance(t, ast.Name) and t.id == "jinja" for t in node.targets
			):
				registered = ast.literal_eval(node.value)["methods"]
		self.assertTrue(registered)

		problems = []

		def check(label, text):
			for block in re.findall(r"\{\{.*?\}\}|\{%.*?%\}", text, flags=re.S):
				if re.search(r"\bretail_store\.[A-Za-z_]\w*\s*\(", block):
					problems.append((label, block))
				for match in re.finditer(r"\bretail_store(?:\.[A-Za-z_]\w*)+\s*\(", block):
					problems.append((label, match.group(0)))
				for name in registered:
					if name in block:
						problems.append((label, block))

		def walk(label, value):
			if isinstance(value, dict):
				for child in value.values():
					walk(label, child)
			elif isinstance(value, list):
				for child in value:
					walk(label, child)
			elif isinstance(value, str):
				check(label, value)

		for path in ROOT.rglob("*"):
			if not path.is_file() or "__pycache__" in path.parts or "tests" in path.parts:
				continue
			if path.suffix in (".html", ".htm", ".md", ".py"):
				check(str(path.relative_to(ROOT)), path.read_text(errors="ignore"))
			elif path.suffix == ".json":
				try:
					walk(str(path.relative_to(ROOT)), json.loads(path.read_text()))
				except ValueError:
					pass
		self.assertEqual(problems, [])

	def test_frontend(self):
		node = shutil.which("node")
		if not node:
			self.skipTest("Node.js is required for the frontend test")
		result = subprocess.run(
			[node, str(Path(__file__).with_name("test_register_followup.js"))],
			env=dict(os.environ), capture_output=True, text=True, timeout=30,
		)
		self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
