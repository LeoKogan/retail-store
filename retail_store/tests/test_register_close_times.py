import unittest
from types import SimpleNamespace
from unittest.mock import patch

import frappe


class Row(dict):
	def __getattr__(self, key):
		return self.get(key)

	def __setattr__(self, key, value):
		self[key] = value


def matches(row, filters):
	for key, wanted in (filters or {}).items():
		value = row.get(key)
		if isinstance(wanted, (list, tuple)) and len(wanted) == 2:
			op, arg = wanted
			if op == "in" and value not in arg:
				return False
			if op == ">=" and (value is None or str(value) < str(arg)):
				return False
			if op == "between" and (value is None or not str(arg[0]) <= str(value) <= str(arg[1])):
				return False
		elif value != wanted:
			return False
	return True


class TestRegisterCloseAndTimes(unittest.TestCase):
	def setUp(self):
		from retail_store.pos import close_preview

		self.cp = close_preview
		self.opening = Row(
			name="OPEN-1", pos_profile="Register", company="Company", user="a@example.com",
			period_start_date="2026-12-29 09:00:00",
			balance_details=[Row(mode_of_payment="Cash", opening_amount=100)],
		)
		self.data = {
			"Sales Invoice": [], "Sales Invoice Payment": [], "Sales Invoice Item": [],
			"Account": [Row(name="Exchange Clearing - CG", company="Company", account_name="Exchange Clearing")],
			"Mode of Payment Account": [Row(parent="Exchange Clearing", company="Company", default_account="Exchange Clearing - CG")],
			"Helcim Terminal": [Row(pos_profile="Register", device_code="433S")],
			"Helcim Transaction": [],
		}

		def get_all(doctype, filters=None, fields=None, pluck=None, **kwargs):
			rows = [r for r in self.data.get(doctype, []) if matches(r, filters)]
			return [r.get(pluck) for r in rows] if pluck else rows

		def get_value(doctype, name, field=None, **kwargs):
			if doctype == "Mode of Payment":
				return "Cash" if name == "Cash" else "Bank"
			for row in self.data.get(doctype, []):
				if row.get("name") == name:
					return row.get(field)
			return None

		def single(doctype, field):
			return "Helcim Card" if doctype == "Helcim Settings" else None

		db = SimpleNamespace(get_value=get_value, exists=lambda *a, **k: True, get_single_value=single)
		meta = SimpleNamespace(has_field=lambda name: True)
		self.add(patch.object(frappe, "get_all", side_effect=get_all, create=True))
		self.add(patch.object(frappe, "db", db))
		self.add(patch.object(frappe, "get_meta", return_value=meta, create=True))
		self.add(patch.object(frappe, "get_cached_doc", return_value=Row(name="Register"), create=True))
		self.add(patch("retail_store.pos.invoice_mode.get_sale_doctype", return_value="Sales Invoice"))
		self.add(patch.object(close_preview, "_profile_modes", return_value=[
			{"mode_of_payment": "Cash", "is_cash": True},
			{"mode_of_payment": "Helcim Card", "is_cash": False},
		]))
		self.add(patch.object(close_preview, "get_submitted_movements", return_value=[]))
		self.add(patch.object(close_preview, "_company_currency", return_value="CAD"))
		self.add(patch("retail_store.pos.register._mode_hidden", return_value=False))

	def add(self, p):
		value = p.start()
		self.addCleanup(p.stop)
		return value

	def invoice(self, name, payments, is_return=0, linked=True, owner="a@example.com",
				discount=0, items=None, docstatus=1, opening="OPEN-1", created="2026-12-29 19:30:00"):
		self.data["Sales Invoice"].append(Row(
			name=name, docstatus=docstatus, pos_profile="Register", is_pos=1, is_return=is_return,
			retail_opening_entry=opening if linked else None, owner=owner,
			creation=created, discount_amount=discount,
		))
		for mode, amount, *extra in payments:
			row = Row(parent=name, parenttype="Sales Invoice", mode_of_payment=mode, amount=amount,
					  account="Exchange Clearing - CG" if mode == "Exchange Clearing" else mode)
			if extra:
				row.update(extra[0])
			self.data["Sales Invoice Payment"].append(row)
		for item in items or []:
			self.data["Sales Invoice Item"].append(Row(parent=name, parenttype="Sales Invoice", **item))

	def exchange(self):
		self.invoice("RET", [("Exchange Clearing", -18.90), ("Cash", -5)], is_return=1, linked=False)
		self.invoice("NEW", [("Exchange Clearing", 18.90), ("Cash", 2)])
		self.invoice("SALE", [("Cash", 40)])
		next(row for row in self.data["Sales Invoice"] if row.name == "RET").return_against = "SALE"

	def test_exchange_nets_to_zero_and_refunds_are_signed(self):
		self.exchange()
		rows = self.cp.expected_rows(self.opening)
		amounts = {r["mode_of_payment"]: r["expected_amount"] for r in rows}
		self.assertNotIn("Exchange Clearing", amounts)
		self.assertEqual(amounts["Cash"], 137)
		self.assertEqual(sum(amounts.values()), 137)
		self.assertEqual(self.cp.exchange_clearing_summary(self.opening),
						 {"exchange_clearing_net": 0, "exchange_clearing_warning": ""})

	def test_unbalanced_clearing_is_warning_only(self):
		self.invoice("NEW", [("Exchange Clearing", 18.90)])
		self.assertNotIn("Exchange Clearing", [r["mode_of_payment"] for r in self.cp.expected_rows(self.opening)])
		result = self.cp.exchange_clearing_summary(self.opening)
		self.assertEqual(result["exchange_clearing_net"], 18.90)
		self.assertIn("18.90", result["exchange_clearing_warning"])

	def test_other_mode_posting_to_clearing_account(self):
		self.data["Mode of Payment Account"].append(
			Row(parent="Exchange Alias", company="Company", default_account="Exchange Clearing - CG"))
		self.invoice("A", [("Exchange Alias", 10, {"account": "Exchange Clearing - CG"})])
		self.assertNotIn("Exchange Alias", [r["mode_of_payment"] for r in self.cp.expected_rows(self.opening)])

	def test_close_excludes_sessionless_returns_and_keeps_related_returns(self):
		self.invoice("SALE", [("Cash", 180.20)])
		self.invoice("LINKED-RETURN", [("Cash", -10)], is_return=1)
		previous = {
			"00002": 40.54, "00006": 40, "00007": 40, "00019": 40,
			"00021": 40, "00023": 40, "00025": 40,
		}
		self.invoice("PREVIOUS-SALE", [("Cash", 500)], opening="OPEN-OLD")
		for i, (suffix, amount) in enumerate(previous.items()):
			name = "ACC-SINV-2026-" + suffix
			self.invoice(name, [("Cash", -amount)], is_return=1, linked=False)
			if i % 2:
				self.data["Sales Invoice"][-1].return_against = "PREVIOUS-SALE"

		rows = self.cp.expected_rows(self.opening)
		cash = next(r["expected_amount"] for r in rows if r["mode_of_payment"] == "Cash")
		self.assertAlmostEqual(cash, 270.20, places=2)
		self.assertEqual(set(self.cp.session_invoices(self.opening)), {"SALE", "LINKED-RETURN"})

		self.invoice("RELATED-RETURN", [("Cash", -5)], is_return=1, linked=False)
		self.data["Sales Invoice"][-1].return_against = "SALE"
		self.invoice("OTHER-SESSION-RETURN", [("Cash", -8)], is_return=1, opening="OPEN-OLD")
		self.data["Sales Invoice"][-1].return_against = "SALE"
		self.invoice("DRAFT-RETURN", [("Cash", -9)], is_return=1, linked=False, docstatus=0)
		self.data["Sales Invoice"][-1].return_against = "SALE"

		self.assertEqual(
			set(self.cp.session_invoices(self.opening)),
			{"SALE", "LINKED-RETURN", "RELATED-RETURN"},
		)
		rows = self.cp.expected_rows(self.opening)
		cash = next(r["expected_amount"] for r in rows if r["mode_of_payment"] == "Cash")
		self.assertAlmostEqual(cash, 265.20, places=2)

	def test_close_deducts_cash_change_once_per_invoice(self):
		from retail_store.pos.helcim_reconciliation import helcim_reconciliation

		self.opening.name = "POS-OPE-2026-00001"
		sales = [
			("00010", 50.00, 12.20),
			("00011", 20.00, 1.10),
			("00013", 25.20, 0),
			("00016", 18.90, 0),
			("00017", 0.10, 0),
			("00026", 20.00, 1.10),
			("00027", 20.00, 1.10),
			("00029", 6.30, 0),
			("00031", 20.00, 1.10),
			("00033", 6.30, 0),
		]
		for suffix, amount, change in sales:
			self.invoice("ACC-SINV-2026-" + suffix, [("Cash", amount, {"type": "Cash"})],
						 opening=self.opening.name)
			self.data["Sales Invoice"][-1].update(
				change_amount=change, base_change_amount=change,
				account_for_change_amount="Cash",
			)
		self.invoice("ACC-SINV-2026-00014", [("Cash", -6.30, {"type": "Cash"})],
					 is_return=1, linked=False)
		self.data["Sales Invoice"][-1].return_against = "ACC-SINV-2026-00013"

		self.invoice("OTHER-SESSION", [("Cash", 100, {"type": "Cash"})], opening="OPEN-OTHER")
		self.data["Sales Invoice"][-1].update(change_amount=40, account_for_change_amount="Cash")

		self.assertAlmostEqual(self.cp.processed_by_mode(self.opening)["Cash"], 163.90, places=2)
		rows = self.cp.expected_rows(self.opening)
		amounts = {r["mode_of_payment"]: r["expected_amount"] for r in rows}
		self.assertEqual(amounts["Cash"], 263.90)
		self.assertEqual(round(sum(r["expected_amount"] for r in rows), 2), 263.90)

		with patch("retail_store.pos.helcim_reconciliation.now_datetime",
				   return_value="2026-12-29 23:00:00"):
			reconciliation = helcim_reconciliation(self.opening)
		self.assertEqual(reconciliation["register_total"], 0)
		self.assertEqual(reconciliation["helcim_total"], 0)
		self.assertEqual(reconciliation["unmatched_payments"], [])

	def test_split_payment_change_uses_change_account(self):
		from retail_store.pos.helcim_reconciliation import helcim_reconciliation

		self.invoice(
			"SPLIT",
			[
				("Helcim Card", 30, {"type": "Bank", "helcim_transaction": "H1"}),
				("Cash", 20, {"type": "Cash"}),
				("Cash", 5, {"type": "Cash"}),
			],
		)
		self.data["Sales Invoice"][-1].update(
			change_amount=7.50, base_change_amount=7.50, account_for_change_amount="Cash"
		)
		self.data["Helcim Transaction"].append(Row(
			name="H1", status="Approved", transaction_type="Purchase", amount=30,
			invoice="SPLIT", invoice_doctype="Sales Invoice", pos_profile="Register",
			creation="2026-12-29 19:30:00",
		))
		self.invoice("NO-CHANGE-ACCOUNT", [("Cash", 20)])
		self.data["Sales Invoice"][-1].update(change_amount=2.50)

		totals = self.cp.processed_by_mode(self.opening)
		self.assertEqual(totals["Cash"], 35.00)
		self.assertEqual(totals["Helcim Card"], 30.00)
		self.assertEqual(self.data["Sales Invoice Payment"][1].amount, 20)
		with patch("retail_store.pos.helcim_reconciliation.now_datetime",
				   return_value="2026-12-29 23:00:00"):
			reconciliation = helcim_reconciliation(self.opening)
		self.assertEqual(reconciliation["matched_count"], 1)
		self.assertEqual(reconciliation["register_total"], 30)

	def test_change_follows_designated_non_cash_account(self):
		self.invoice(
			"DESIGNATED",
			[
				("Cash", 10, {"type": "Cash"}),
				("Helcim Card", 20, {"type": "Bank"}),
			],
		)
		self.data["Sales Invoice"][-1].update(
			change_amount=3, account_for_change_amount="Helcim Card"
		)
		self.assertEqual(self.cp.processed_by_mode(self.opening), {"Cash": 10, "Helcim Card": 17})

	def test_return_summary_excludes_sessionless_returns(self):
		self.invoice("SALE", [("Cash", 20)])
		self.invoice("RETURN", [("Cash", -5)], is_return=1)
		self.invoice("UNLINKED", [("Cash", -8)], is_return=1, linked=False)
		from unittest.mock import Mock
		frappe.db.has_column = Mock(return_value=False)
		frappe.db.sql = Mock(return_value=[
			Row(name="SALE", grand_total=20, is_return=0, retail_exchange_ref=None),
			Row(name="RETURN", grand_total=-5, is_return=1, retail_exchange_ref=None),
			Row(name="UNLINKED", grand_total=-8, is_return=1, retail_exchange_ref=None),
		])
		result = self.cp.shift_return_totals(self.opening)
		self.assertEqual(result["returns_count"], 1)
		self.assertEqual(result["returns_total"], 5)

	def test_returns_from_other_sessions_are_excluded(self):
		self.invoice("OLD", [("Cash", -20)], is_return=1, linked=False, created="2026-12-28 10:00:00")
		self.invoice("OTHER", [("Cash", -30)], is_return=1, opening="OPEN-2")
		self.assertEqual(self.cp.session_invoices(self.opening), [])

	def test_discounts_by_owner(self):
		item = {"qty": 2, "discount_amount": 3, "discount_percentage": 0, "price_list_rate": 20}
		self.invoice("A", [], discount=4, items=[item, item])
		self.invoice("B", [], items=[{"qty": 1, "discount_amount": 0, "discount_percentage": 10, "price_list_rate": 20}])
		self.invoice("C", [], owner="b@example.com", discount=1)
		self.invoice("D", [], owner="b@example.com")
		self.invoice("DRAFT", [], discount=100, docstatus=0)
		self.invoice("RETURN", [], discount=-4, is_return=1, items=[item])
		self.invoice("OTHER", [], discount=100, opening="OPEN-2")
		with patch.object(frappe.utils, "get_fullname", side_effect=lambda u: {"a@example.com": "Alice", "b@example.com": "Bob"}[u], create=True):
			rows = self.cp.discounts_by_cashier(self.opening)
		self.assertEqual([(r["cashier"], r["discounted_sales"], r["discount_total"]) for r in rows],
						 [("a@example.com", 2, 18), ("b@example.com", 1, 1)])

	def test_helcim_reconciliation(self):
		from retail_store.pos.helcim_reconciliation import helcim_reconciliation

		self.invoice("S1", [("Helcim Card", 20, {"helcim_transaction": "T1", "reference_no": "100"})])
		self.invoice("S2", [("Helcim Card", 30, {"reference_no": "missing"})])
		self.invoice("S3", [("Helcim Card", 40)], docstatus=0)
		self.invoice("R1", [("Helcim Card", -5, {"reference_no": "105"})], is_return=1)
		def txn(name, status, amount, invoice, **kw):
			row = Row(name=name, status=status, amount=amount, invoice=invoice,
					  invoice_doctype="Sales Invoice", transaction_type="Purchase",
					  creation="2026-12-29 19:30:00", pos_profile="Register", device_code="433S",
					  transaction_id="")
			row.update(kw)
			self.data["Helcim Transaction"].append(row)
		txn("T1", "Approved", 20, "S1", transaction_id="100")
		txn("T2", "Approved", 40, "S3")
		txn("T3", "Cancelled", 10, "S2")
		txn("T4", "Timed Out", 11, "S2")
		txn("T5", "Refunded", 5, "R1", transaction_type="Refund", transaction_id="105")
		txn("T6", "Approved", 99, "", pos_profile="Other Register", device_code="other")
		txn("T7", "Approved", 7, "", pos_profile="", device_code="")
		with patch.object(__import__("retail_store.pos.helcim_reconciliation", fromlist=["x"]), "now_datetime",
						  return_value="2026-12-29 23:00:00"):
			r = helcim_reconciliation(self.opening)
		self.assertEqual(r["matched_count"], 2)
		self.assertEqual([x["transaction"] for x in r["unmatched_transactions"]], ["T2", "T7"])
		self.assertEqual([x["invoice"] for x in r["unmatched_payments"]], ["S2"])
		self.assertEqual([x["transaction"] for x in r["unresolved"]], ["T4"])
		self.assertEqual(r["helcim_total"], 62)
		self.assertEqual(r["register_total"], 45)

	def test_receipt_times_in_edmonton(self):
		from retail_store.pos import receipt

		doc = Row(posting_date="2026-12-29", posting_time="09:16:16.911248")
		with patch.object(frappe.utils, "get_system_timezone", return_value="America/Edmonton", create=True):
			self.assertEqual(receipt.receipt_datetime(doc), "Dec 29, 9:16 AM")
			self.assertEqual(receipt.payment_datetime(doc), "Dec 29, 9:16 AM")
		doc = Row(posting_date="2026-12-30", posting_time="01:30:00")
		with patch.object(frappe.utils, "get_system_timezone", return_value="UTC", create=True), \
			 patch("retail_store.pos.receipt.get_datetime", side_effect=__import__("datetime").datetime.fromisoformat):
			from datetime import datetime
			from zoneinfo import ZoneInfo
			expected = datetime.fromisoformat("2026-12-30T01:30:00+00:00").astimezone(ZoneInfo("America/Edmonton"))
			hour = expected.hour % 12 or 12
			self.assertEqual(receipt.receipt_datetime(doc), f"Dec 29, {hour}:30 PM")

	def test_submit_exchange_links_return_and_closes_balanced(self):
		from unittest.mock import MagicMock
		from retail_store.pos import exchange

		meta = SimpleNamespace(has_field=lambda name: True)

		def document(name, total, is_return=0):
			d = Row(name=name, doctype="Sales Invoice", grand_total=total, rounded_total=0,
					is_return=is_return, payments=[], meta=meta, docstatus=0, customer="Customer",
					company="Company")
			d.set_warehouse = None
			d.append = lambda field, row: d[field].append(Row(row))
			d.insert = MagicMock()
			def submit():
				d.docstatus = 1
			d.submit = submit
			return d

		original = document("ORIG", 18.90)
		original.payments = [Row(mode_of_payment="Cash", amount=18.90)]
		ret = document("EX-RET", -18.90, 1)
		sale = document("EX-NEW", 18.90)
		sale.retail_opening_entry = "OPEN-1"

		db = frappe.db
		base = db.get_value
		def get_value(dt, name, field=None, **kw):
			if dt == "Sales Invoice Item":
				return 1
			return base(dt, name, field, **kw)
		db.get_value = get_value
		db.set_value = MagicMock()

		with patch.object(frappe, "get_doc", return_value=original, create=True), \
			 patch.object(frappe, "parse_json", side_effect=lambda x: x, create=True), \
			 patch.object(exchange, "require_till"), \
			 patch.object(exchange, "_returned_qty", return_value=0), \
			 patch.object(exchange, "_make_return", return_value=ret), \
			 patch.object(exchange, "ensure_exchange_clearing"), \
			 patch.object(exchange, "ensure_exchange_field"), \
			 patch("retail_store.pos.register.require_open_register"), \
			 patch("retail_store.pos.register._build_invoice", return_value=sale), \
			 patch("retail_store.pos.register.return_block_reason", return_value=None), \
			 patch("retail_store.pos.register._opening_name", return_value="OPEN-1"):
			exchange.submit_exchange("Sales Invoice", "ORIG",
									 return_items=[{"item_code": "A", "qty": 1}],
									 new_items=[{"item_code": "B", "qty": 1}],
									 pos_profile="Register")
		self.assertEqual(ret.retail_opening_entry, "OPEN-1")
		for d in (ret, sale):
			self.invoice(d.name, [(p.mode_of_payment, p.amount) for p in d.payments],
						 is_return=d.is_return, opening=d.retail_opening_entry)
		self.assertEqual(self.cp.exchange_clearing_summary(self.opening)["exchange_clearing_net"], 0)
		rows = self.cp.expected_rows(self.opening)
		self.assertNotIn("Exchange Clearing", [r["mode_of_payment"] for r in rows])
		self.assertEqual(sum(r["expected_amount"] for r in rows), 100)
