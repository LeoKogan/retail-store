"""The web register against a real site: bench --site <site> run-tests --module retail_store.tests.test_web_register

Everything is created in its own company and rolled back.
"""

import unittest

try:
	import frappe
	from frappe.tests import IntegrationTestCase
except ImportError as error:
	raise unittest.SkipTest("needs a bench") from error

from frappe.utils import add_to_date, flt, now, today

from retail_store import store_credit
from retail_store.pos import cash, cash_rounding, close_preview, customer, gift_cards, layaway, register
from retail_store.pos.gift_card_setup import set_up_gift_cards
from retail_store.pos.permissions import grant_till_rights
from retail_store.store_credit_setup import set_up_store_credit

COMPANY = "Web Register Test Co"
ITEM = "Web Register Test Item"
CASHIER = "web-register-cashier@example.com"
CARD = "Web Register Test Card"


class TestWebRegister(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		frappe.set_user("Administrator")
		grant_till_rights()
		frappe.db.set_single_value("POS Settings", "invoice_type", "Sales Invoice")
		frappe.db.set_single_value("Global Defaults", "disable_rounded_total", 1)
		frappe.db.set_default("disable_rounded_total", 1)
		frappe.db.set_single_value(
			store_credit.SETTINGS,
			{
				"store_credit_mode_of_payment": None,
				"store_credit_offset_account": None,
				"gift_card_mode_of_payment": None,
				"expired_gift_card_mode_of_payment": None,
			},
		)
		frappe.get_doc(
			doctype="Company", company_name=COMPANY, abbr="WRTC", default_currency="CAD", country="Canada"
		).insert()
		cls.warehouse = frappe.db.get_value("Warehouse", {"company": COMPANY, "is_group": 0, "warehouse_name": "Stores"})
		cls.cash_account = frappe.db.get_value("Account", {"company": COMPANY, "account_type": "Cash", "is_group": 0})
		mode = frappe.get_doc("Mode of Payment", "Cash")
		if not any(row.company == COMPANY for row in mode.accounts):
			mode.append("accounts", {"company": COMPANY, "default_account": cls.cash_account})
			mode.save()
		bank = frappe.get_doc(
			doctype="Account", account_name="Card Clearing", company=COMPANY, account_type="Bank",
			parent_account=frappe.db.get_value("Account", {"company": COMPANY, "root_type": "Asset", "is_group": 1, "account_type": "Bank"})
			or frappe.db.get_value("Account", {"company": COMPANY, "root_type": "Asset", "is_group": 1}),
		).insert()
		frappe.get_doc(
			doctype="Mode of Payment", mode_of_payment=CARD, type="Bank", enabled=1,
			accounts=[{"company": COMPANY, "default_account": bank.name}],
		).insert()
		frappe.get_doc(
			doctype="Item", item_code=ITEM, item_group=frappe.db.get_value("Item Group", {"is_group": 0}), stock_uom="Nos", is_stock_item=1
		).insert()
		frappe.get_doc(doctype="Item Price", item_code=ITEM, price_list="Standard Selling", price_list_rate=10.02).insert()
		stock = frappe.get_doc(
			doctype="Stock Entry", stock_entry_type="Material Receipt", company=COMPANY,
			items=[{"item_code": ITEM, "qty": 500, "t_warehouse": cls.warehouse, "basic_rate": 1}],
		)
		stock.insert()
		stock.submit()
		cls.walk_in = frappe.get_doc(doctype="Customer", customer_name="Web Register Walk-in", customer_type="Individual").insert().name
		cls.profile = frappe.get_doc(
			doctype="POS Profile",
			__newname="Web Register Test Till",
			company=COMPANY,
			customer=cls.walk_in,
			currency="CAD",
			selling_price_list="Standard Selling",
			warehouse=cls.warehouse,
			write_off_account=frappe.db.get_value("Account", {"company": COMPANY, "root_type": "Expense", "is_group": 0}),
			write_off_cost_center=frappe.db.get_value("Company", COMPANY, "cost_center"),
			account_for_change_amount=cls.cash_account,
			payments=[{"mode_of_payment": "Cash", "default": 1}, {"mode_of_payment": CARD}],
		).insert().name
		set_up_store_credit(COMPANY)
		set_up_gift_cards(COMPANY)
		user = frappe.get_doc(doctype="User", email=CASHIER, first_name="Cashier", send_welcome_email=0)
		user.append("roles", {"role": "Sales Associate"})
		user.append("roles", {"role": "Employee"})
		user.insert()
		profile = frappe.get_doc("POS Profile", cls.profile)
		profile.append("applicable_for_users", {"user": CASHIER, "default": 1})
		profile.save()

	def setUp(self):
		frappe.set_user("Administrator")
		self.customer = frappe.get_doc(
			doctype="Customer", customer_name=frappe.generate_hash(length=10), customer_type="Individual"
		).insert().name
		frappe.set_user(CASHIER)
		if not frappe.db.exists("POS Opening Entry", {"user": CASHIER, "status": "Open", "docstatus": 1}):
			cash.open_register(self.profile, COMPANY, cash_amounts={"Cash": 100})
			opening = register._open_shift()
			# A closing takes sales from the opening time on, to the second.
			frappe.db.set_value("POS Opening Entry", opening.name, "period_start_date", add_to_date(now(), seconds=-2))
		self.opening = register._open_shift().name

	def tearDown(self):
		frappe.set_user("Administrator")

	def cart(self, qty=1, **values):
		return {
			"pos_profile": self.profile,
			"customer": self.walk_in,
			"device_id": "browser-1",
			"items": [{"item_code": ITEM, "qty": qty, "rate": 10.02}],
			"payments": [],
			**values,
		}

	def pay(self, cart, mode, amount, **tender):
		result = register.take_payment(cart, {"mode_of_payment": mode, "amount": amount, **tender})
		cart.update(name=result["name"], payments=result["payments"])
		return result

	def sell(self, cart=None, given=10):
		cart = cart or self.cart()
		self.assertTrue(self.pay(cart, "Cash", given)["settled"])
		return frappe.get_doc("Sales Invoice", register.submit_sale(cart)["name"])

	def ledger(self, voucher):
		rows = frappe.get_all(
			"GL Entry", filters={"voucher_no": voucher, "is_cancelled": 0}, fields=["account", "debit", "credit"]
		)
		totals = {}
		for row in rows:
			totals[row.account] = flt(totals.get(row.account, 0) + row.debit - row.credit, 2)
		return totals

	# A sale is the same document as on the desk till

	def test_sale_is_a_till_sales_invoice(self):
		doc = self.sell(given=20)
		self.assertEqual((1, 1, 1, "Paid", CASHIER), (doc.docstatus, doc.is_pos, doc.is_created_using_pos, doc.status, doc.owner))
		self.assertEqual((10.02, 0, 10), (doc.grand_total, doc.outstanding_amount, doc.change_amount))
		ledger = self.ledger(doc.name)
		self.assertEqual(10, ledger[self.cash_account])
		self.assertEqual(0.02, ledger[cash_rounding.get_round_off_account(COMPANY)])
		self.assertTrue(frappe.db.exists("Stock Ledger Entry", {"voucher_no": doc.name}))

	def test_cash_is_rounded_up_too(self):
		doc = self.sell(self.cart(qty=4), given=40.10)  # 40.08
		self.assertEqual((0, 0), (doc.outstanding_amount, doc.change_amount))
		self.assertEqual(40.10, self.ledger(doc.name)[self.cash_account])

	def test_without_a_round_off_account_cash_is_to_the_cent(self):
		original = frappe.get_cached_value("Company", COMPANY, "round_off_account")
		frappe.db.set_value("Company", COMPANY, "round_off_account", None)
		frappe.clear_document_cache("Company", COMPANY)
		try:
			cart = self.cart()
			self.assertFalse(self.pay(cart, "Cash", 10)["settled"])
			self.assertTrue(self.pay(cart, "Cash", 0.02)["settled"])
			self.assertEqual(0, frappe.get_doc("Sales Invoice", register.submit_sale(cart)["name"]).write_off_amount)
		finally:
			frappe.db.set_value("Company", COMPANY, "round_off_account", original)
			frappe.clear_document_cache("Company", COMPANY)

	def test_the_desk_till_is_not_rounded(self):
		frappe.set_user("Administrator")
		doc = frappe.new_doc("Sales Invoice")
		doc.update({"company": COMPANY, "pos_profile": self.profile, "customer": self.walk_in, "is_pos": 1, "is_created_using_pos": 0, "update_stock": 1})
		doc.append("items", {"item_code": ITEM, "qty": 1, "rate": 10.02, "warehouse": self.warehouse})
		doc.set_missing_values()
		doc.set("payments", [{"mode_of_payment": "Cash", "amount": 10.02}])
		doc.insert()
		doc.submit()
		self.assertEqual((0, 0), (doc.write_off_amount, doc.outstanding_amount))

	# Cards

	def test_a_card_is_refused_everywhere(self):
		before = frappe.db.count("Sales Invoice")
		self.assertRaisesRegex(frappe.ValidationError, "can't confirm", self.pay, self.cart(), CARD, 10.02)
		paid = self.cart(payments=[{"mode_of_payment": CARD, "amount": 10.02}])
		for step in (register.submit_sale, register.park_sale, register.price_cart):
			self.assertRaisesRegex(frappe.ValidationError, "can't confirm", step, paid)
		paid["customer"] = self.customer
		self.assertRaisesRegex(frappe.ValidationError, "can't confirm", register.submit_sale, paid, 1)
		self.assertRaisesRegex(
			frappe.ValidationError, "can't confirm", layaway.create_layaway, self.profile, self.customer, self.cart()["items"], 5, CARD
		)
		self.assertEqual(before, frappe.db.count("Sales Invoice"))
		accepted = {mode["mode_of_payment"]: mode["accepted"] for mode in register.get_boot()["modes"]}
		self.assertFalse(accepted[CARD])
		self.assertTrue(accepted["Cash"])
		self.assertTrue(accepted["Gift Card"])

	def test_an_unpaid_sale_is_refused(self):
		self.assertRaisesRegex(frappe.ValidationError, "unpaid", register.submit_sale, self.cart())

	# Discounts

	def test_discount_limit_holds_for_sales_on_account_and_layaways(self):
		cheap = [{"item_code": ITEM, "qty": 1, "rate": 1}]
		self.assertRaisesRegex(frappe.ValidationError, "Max discount", register.price_cart, self.cart(items=cheap))
		self.assertRaisesRegex(
			frappe.ValidationError, "Max discount", register.submit_sale, self.cart(items=cheap, customer=self.customer), 1
		)
		self.assertRaisesRegex(
			frappe.ValidationError, "Max discount", layaway.create_layaway, self.profile, self.customer, cheap
		)

	# Store credit and gift cards

	def test_store_credit_then_cash(self):
		frappe.set_user("Administrator")
		store_credit.add_credit(self.customer, 5, company=COMPANY)
		frappe.set_user(CASHIER)
		cart = self.cart(customer=self.customer)
		self.pay(cart, "Store Credit", 5)
		self.assertTrue(self.pay(cart, "Cash", 5)["settled"])
		doc = frappe.get_doc("Sales Invoice", register.submit_sale(cart)["name"])
		self.assertEqual(0, store_credit.get_balance(self.customer, COMPANY))
		self.assertEqual("Paid", doc.status)

	def test_gift_card_pays_and_comes_back_on_a_return(self):
		frappe.set_user("Administrator")
		code = frappe.generate_hash(length=8)
		card = gift_cards.issue_gift_card(code, 50, company=COMPANY)["name"]
		frappe.set_user(CASHIER)
		cart = self.cart()
		self.assertTrue(self.pay(cart, "Gift Card", 50, gift_card=code)["settled"])
		sale = register.submit_sale(cart)["name"]
		self.assertEqual(39.98, gift_cards.get_balance(card))
		refund = frappe.get_doc("Sales Invoice", register.process_return("Sales Invoice", sale, self.profile)["name"])
		refund.submit()
		self.assertEqual(50, gift_cards.get_balance(card))

	# Return

	def test_return_gives_the_rounded_cash_back(self):
		sale = self.sell()
		refund = frappe.get_doc("Sales Invoice", register.process_return("Sales Invoice", sale.name, self.profile)["name"])
		refund.submit()
		self.assertEqual((1, 1), (refund.is_pos, refund.is_created_using_pos))
		self.assertEqual(-10, self.ledger(refund.name)[self.cash_account])

	# Parked sales

	def test_park_continue_and_discard(self):
		name = register.park_sale(self.cart())["name"]
		self.assertIn(name, [row.name for row in register.list_parked(self.profile, "browser-1")])
		self.assertRaisesRegex(frappe.ValidationError, "another", register.retrieve_sale, name, "browser-2")
		sale = register.retrieve_sale(name, "browser-1")
		self.assertEqual(name, self.sell(self.cart(name=sale["name"])).name)
		other = register.park_sale(self.cart())["name"]
		register.discard_sale(other, "browser-1")
		self.assertFalse(frappe.db.exists("Sales Invoice", other))

	def test_only_its_own_drafts_can_be_discarded(self):
		frappe.set_user("Administrator")
		doc = frappe.new_doc("Sales Invoice")
		doc.update({"company": COMPANY, "pos_profile": self.profile, "customer": self.walk_in, "is_pos": 1, "is_created_using_pos": 1})
		doc.append("items", {"item_code": ITEM, "qty": 1, "rate": 10.02, "warehouse": self.warehouse})
		doc.insert()
		frappe.set_user(CASHIER)
		self.assertRaisesRegex(frappe.ValidationError, "no longer a draft", register.discard_sale, doc.name)

	# On account and layaway

	def test_on_account_with_part_paid_in_cash(self):
		cart = self.cart(customer=self.customer)
		self.pay(cart, "Cash", 4)
		result = register.submit_sale(cart, on_account=1)
		self.assertEqual(6.02, flt(result["outstanding_amount"], 2))
		self.assertFalse(frappe.db.exists("Sales Invoice", cart["name"]))

	def test_layaway_counts_the_deposits_once(self):
		before = flt(frappe.db.sql("select sum(debit-credit) from `tabGL Entry` where account=%s", self.cash_account)[0][0], 2)
		lay = layaway.create_layaway(self.profile, self.customer, self.cart(qty=2)["items"], 10, "Cash")
		self.assertRaisesRegex(frappe.ValidationError, "Take the remaining", layaway.complete_layaway, lay["name"])
		layaway.record_layaway_payment(lay["name"], 10.04, "Cash")
		done = layaway.complete_layaway(lay["name"])
		invoice = frappe.get_doc("Sales Invoice", done["invoice"])
		self.assertEqual((20.04, 0, "Paid"), (invoice.grand_total, invoice.outstanding_amount, invoice.status))
		after = flt(frappe.db.sql("select sum(debit-credit) from `tabGL Entry` where account=%s", self.cash_account)[0][0], 2)
		self.assertEqual(20.04, flt(after - before, 2))
		self.assertRaisesRegex(frappe.ValidationError, "no longer open", layaway.complete_layaway, lay["name"])

	# Customers

	def test_cashier_adds_a_customer_with_an_address(self):
		created = customer.quick_create_customer(
			first_name="Ann", last_name=frappe.generate_hash(length=6), street="1 Main St", city="Calgary", pos_profile=self.profile
		)
		frappe.set_user("Administrator")
		links = frappe.get_all("Dynamic Link", filters={"link_doctype": "Customer", "link_name": created["customer"], "parenttype": "Address"})
		self.assertEqual(1, len(links))

	# Closing

	def test_closing_expects_what_is_in_the_drawer(self):
		opening = frappe.get_doc("POS Opening Entry", self.opening)
		before = next(row["expected_amount"] for row in close_preview.expected_rows(opening) if row["is_cash"])
		self.sell(given=20)
		layaway.create_layaway(self.profile, self.customer, self.cart()["items"], 5, "Cash")
		parked = register.park_sale(self.cart())["name"]
		expected = next(row["expected_amount"] for row in close_preview.expected_rows(opening) if row["is_cash"])
		self.assertEqual(15, flt(expected - before, 2))
		result = cash.close_register(self.opening, cash_amounts={"Cash": expected})
		closing = frappe.get_last_doc("POS Closing Entry", {"pos_opening_entry": self.opening})
		self.assertEqual(1, closing.docstatus, result)
		row = next(row for row in closing.payment_reconciliation if row.mode_of_payment == "Cash")
		self.assertEqual((expected, 0), (row.expected_amount, row.difference))
		self.assertFalse(frappe.db.exists("Sales Invoice", parked))
		self.assertEqual(today(), str(closing.posting_date))
