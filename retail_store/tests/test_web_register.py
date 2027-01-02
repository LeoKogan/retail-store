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
from retail_store.pos import cash, cash_rounding, close_preview, customer, exchange, gift_card_sales, gift_cards, layaway, register, register_discounts, shared_closing, till_cash
from retail_store.pos.gift_card_setup import set_up_gift_cards
from retail_store.pos.permissions import grant_till_rights
from retail_store.store_credit_setup import set_up_store_credit

COMPANY = "Web Register Test Co"
ITEM = "Web Register Test Item"
SMALL = "Web Register Small Item"  # 4.99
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
				"gift_card_item": None,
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
		for code, price in ((ITEM, 10.02), (SMALL, 4.99)):
			frappe.get_doc(
				doctype="Item", item_code=code, item_group=frappe.db.get_value("Item Group", {"is_group": 0}), stock_uom="Nos", is_stock_item=1
			).insert()
			frappe.get_doc(doctype="Item Price", item_code=code, price_list="Standard Selling", price_list_rate=price).insert()
		stock = frappe.get_doc(
			doctype="Stock Entry", stock_entry_type="Material Receipt", company=COMPANY,
			items=[{"item_code": code, "qty": 500, "t_warehouse": cls.warehouse, "basic_rate": 1} for code in (ITEM, SMALL)],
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

	def test_products_found_at_the_till_have_pictures(self):
		frappe.set_user("Administrator")
		frappe.db.set_value("Item", ITEM, "image", "/files/item.jpg")
		# A variant without a picture shows its main product's.
		frappe.db.set_value("Item", SMALL, {"image": None, "variant_of": frappe.db.get_value("Item", ITEM, "name")})
		self.addCleanup(frappe.db.set_value, "Item", ITEM, "image", None)
		self.addCleanup(frappe.db.set_value, "Item", SMALL, "variant_of", None)
		frappe.set_user(CASHIER)
		for code in (ITEM, SMALL):
			self.assertEqual(register.get_item(code, self.profile)["image"], "/files/item.jpg")
			self.assertEqual(register.search_items(code, self.profile)[0]["image"], "/files/item.jpg")

	def test_the_customer_sees_pictures_and_the_discounts_name(self):
		before = frappe.db.get_value("Item", ITEM, "image")
		self.addCleanup(frappe.db.set_value, "Item", ITEM, "image", before)
		frappe.db.set_value("Item", ITEM, "image", "/files/soap.png")
		rule = self.promotion("Friends Discount", 20)
		_, cart = self.choose(rule)
		register.price_cart(cart)
		shown = register.get_customer_display(self.profile)
		line = shown["items"][0]
		self.assertEqual((ITEM, "/files/soap.png"), (line["item_code"], line["image"]))
		self.assertEqual("Friends Discount", shown["discount_title"])
		self.assertGreater(shown["display_discount_amount"], 0)

	def test_products_are_found_by_any_code_in_any_letter_case(self):
		frappe.set_user("Administrator")
		supplier = frappe.get_doc(doctype="Supplier", supplier_name=frappe.generate_hash(length=10)).insert().name
		group = frappe.db.get_value("Item Group", {"is_group": 0})
		for code, values in {
			"DS-TTF-01": {"barcodes": [{"barcode": "WR55443322"}]},
			"YYCL-DST-01": {"supplier_items": [{"supplier": supplier, "supplier_part_no": "QX-771"}]},
			"KIDSCARF-9": {"item_name": "Red wool scarf"},
			"YYCL-HAT-02": {"item_name": "Blue beads hat"},
			"YYCL-DST-OLD": {"disabled": 1},
		}.items():
			item = frappe.get_doc(doctype="Item", item_code=code, item_group=group, stock_uom="Nos", **values).insert()
			self.addCleanup(self.as_administrator, frappe.delete_doc, "Item", item.name, force=1)
		frappe.set_user(CASHIER)
		found = lambda query: [row["item_code"] for row in register.search_items(query, self.profile)]
		for query in ("DS", "ds"):
			codes = [code for code in found(query) if code in ("DS-TTF-01", "YYCL-DST-01", "KIDSCARF-9", "YYCL-HAT-02")]
			self.assertEqual(codes, ["DS-TTF-01", "YYCL-DST-01", "KIDSCARF-9", "YYCL-HAT-02"])
			self.assertNotIn("YYCL-DST-OLD", found(query))
		self.assertEqual(found("qx-77"), ["YYCL-DST-01"])
		self.assertEqual(found("R55443"), ["DS-TTF-01"])
		self.assertEqual(found("scarf RED"), ["KIDSCARF-9"])
		self.assertEqual(found("DS_TTF"), [])  # _ and % are ordinary characters
		for query in ("wr55443322", "ds-ttf-01"):
			rows = register.search_items(query, self.profile)
			self.assertEqual([(row["item_code"], row["exact"]) for row in rows], [("DS-TTF-01", True)])
		self.assertFalse(register.search_items("ds-ttf-0", self.profile)[0].get("exact"))

	def new_item(self, code, stock=0, **values):
		"""A product of its own for one test, with `stock` of it in the register's store."""
		user = frappe.session.user
		frappe.set_user("Administrator")
		frappe.get_doc(
			doctype="Item", item_code=code, item_group=frappe.db.get_value("Item Group", {"is_group": 0}),
			stock_uom="Nos", **{"is_stock_item": 1, **values},
		).insert()
		frappe.get_doc(doctype="Item Price", item_code=code, price_list="Standard Selling", price_list_rate=10).insert()
		if stock:
			self.receive(code, stock)
		frappe.set_user(user)
		return code

	def receive(self, code, qty):
		doc = frappe.get_doc(
			doctype="Stock Entry", stock_entry_type="Material Receipt", company=COMPANY,
			items=[{"item_code": code, "qty": qty, "t_warehouse": self.warehouse, "basic_rate": 4}],
		).insert()
		doc.submit()
		return doc

	def in_store(self, code):
		return flt(frappe.db.get_value("Bin", {"item_code": code, "warehouse": self.warehouse}, "actual_qty"))

	def sell_item(self, code, qty):
		return self.sell(self.cart(items=[{"item_code": code, "qty": qty, "rate": 10}]), given=10 * qty)

	def test_the_cashier_sees_what_is_left_and_the_customer_does_not(self):
		code = self.new_item("WR-LEFT-2", stock=2)
		service = self.new_item("WR-SERVICE", is_stock_item=0)
		cart = self.cart(items=[{"item_code": code, "qty": 3, "rate": 10}, {"item_code": service, "qty": 1, "rate": 10}])
		self.assertEqual([2, None], [row["stock_left"] for row in register.price_cart(cart)["items"]])
		for row in register.get_customer_display(self.profile)["items"]:
			self.assertNotIn("stock_left", row)
		left = {row["item_code"]: row["stock_left"] for row in register.search_items("WR-", self.profile)}
		self.assertEqual((2, None), (left[code], left[service]))

	def test_a_sale_goes_through_with_none_left(self):
		self.assertFalse(frappe.db.get_single_value("Stock Settings", "allow_negative_stock"))
		code = self.new_item("WR-NONE-LEFT", stock=2)
		sale = self.sell_item(code, 5)
		self.assertEqual((1, -3), (sale.docstatus, self.in_store(code)))
		frappe.set_user("Administrator")
		# A delivery that doesn't bring the store back above zero is not refused.
		self.receive(code, 1)
		self.assertEqual(-2, self.in_store(code))
		# Stock that isn't there can't be moved or sold elsewhere.
		move = frappe.get_doc(
			doctype="Stock Entry", stock_entry_type="Material Issue", company=COMPANY,
			items=[{"item_code": code, "qty": 1, "s_warehouse": self.warehouse}],
		)
		self.assertRaises(frappe.ValidationError, lambda: move.insert().submit())
		desk = frappe.copy_doc(sale)
		desk.retail_web_register = 0
		self.assertRaises(frappe.ValidationError, lambda: desk.insert().submit())
		self.assertFalse(frappe.db.get_single_value("Stock Settings", "allow_negative_stock"))

	def test_cancelling_and_counting_below_zero(self):
		code = self.new_item("WR-CANCEL", stock=1)
		first, second = self.sell_item(code, 2), self.sell_item(code, 2)
		self.assertEqual(-3, self.in_store(code))
		frappe.set_user("Administrator")
		frappe.get_doc("Sales Invoice", first.name).cancel()
		self.assertEqual(-1, self.in_store(code))
		frappe.get_doc(
			doctype="Stock Reconciliation", purpose="Stock Reconciliation", company=COMPANY,
			items=[
				{"item_code": name, "warehouse": self.warehouse, "qty": 2, "valuation_rate": 4}
				for name in (code, self.new_item("WR-COUNTED", stock=5))
			],
		).insert().submit()
		self.assertEqual((2, 2), (self.in_store(code), self.in_store("WR-COUNTED")))

	def test_a_product_that_was_never_received_can_be_sold(self):
		code = self.new_item("WR-NEVER")
		sale = self.sell_item(code, 1)
		self.assertEqual(-1, self.in_store(code))
		self.assertEqual(1, sale.items[0].allow_zero_valuation_rate)
		# Its cost is used when ERPNext knows one.
		known = self.sell_item(self.new_item("WR-NEVER-COST", valuation_rate=4), 1)
		self.assertEqual(0, known.items[0].allow_zero_valuation_rate)

	def test_a_return_below_zero(self):
		code = self.new_item("WR-RETURN", stock=1)
		sale = self.sell_item(code, 4)
		row = sale.items[0].name
		cart = self.cart(items=[], exchange={"original": sale.name, "return_items": [{"row": row, "qty": 1}], "refund_mode": "Cash"})
		register.submit_sale(cart)
		self.assertEqual(-2, self.in_store(code))

	def test_batch_products_still_need_stock(self):
		frappe.db.set_single_value("Stock Settings", "enable_serial_and_batch_no_for_item", 1)
		code = self.new_item("WR-BATCH", has_batch_no=1, create_new_batch=1, batch_number_series="WRB-.#####")
		with self.assertRaises(frappe.ValidationError):
			self.sell_item(code, 1)

	def test_a_product_that_is_not_sold_does_not_hide_the_others(self):
		frappe.set_user("Administrator")
		group = frappe.db.get_value("Item Group", {"is_group": 0})
		codes = [f"ZQ-{number:02}" for number in range(1, 31)]
		for code, values in {"ZQ": {"disabled": 1}, "ZQX": {"is_sales_item": 0}, **{code: {} for code in codes}}.items():
			item = frappe.get_doc(doctype="Item", item_code=code, item_group=group, stock_uom="Nos", **values).insert()
			self.addCleanup(self.as_administrator, frappe.delete_doc, "Item", item.name, force=1)
		frappe.set_user(CASHIER)
		for query in ("z", "zq", "ZQ", "zq-"):
			rows = register.search_items(query, self.profile)
			self.assertEqual(20, len(rows), query)
			self.assertEqual("zq" == query.lower(), rows[0].get("exact") is False, query)
		self.assertEqual(codes[:20], [row["item_code"] for row in register.search_items("zq", self.profile)])
		self.assertEqual([], register.search_items("zqx", self.profile))

	def as_administrator(self, run, *args, **kwargs):
		frappe.set_user("Administrator")
		run(*args, **kwargs)

	def test_sale_is_a_till_sales_invoice(self):
		doc = self.sell(given=20)
		self.assertEqual((1, 1, 1, "Paid", CASHIER), (doc.docstatus, doc.is_pos, doc.is_created_using_pos, doc.status, doc.owner))
		self.assertEqual((10.02, 0, 10), (doc.grand_total, doc.outstanding_amount, doc.change_amount))
		ledger = self.ledger(doc.name)
		self.assertEqual(10, ledger[self.cash_account])
		self.assertEqual(0.02, ledger[cash_rounding.get_round_off_account(COMPANY)])
		self.assertTrue(frappe.db.exists("Stock Ledger Entry", {"voucher_no": doc.name}))

	def test_cheques_are_refused(self):
		frappe.set_user("Administrator")
		if not frappe.db.exists("Mode of Payment", "Cheque"):
			frappe.get_doc(doctype="Mode of Payment", mode_of_payment="Cheque", type="Bank", enabled=1).insert()
		kind = frappe.db.get_value("Mode of Payment", "Cheque", "type")
		self.addCleanup(frappe.db.set_value, "Mode of Payment", "Cheque", "type", kind)
		for mode_type in ("Bank", "Cash"):  # even one set up as cash
			frappe.db.set_value("Mode of Payment", "Cheque", "type", mode_type)
			frappe.set_user(CASHIER)
			with self.assertRaisesRegex(frappe.ValidationError, "Cheque"):
				self.pay(self.cart(), "Cheque", 10)
			frappe.set_user("Administrator")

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

	# Discounts

	def promotion(self, title, percent, code=None, **values):
		"""A Pricing Rule, with a coupon named after its title like ERPNext does."""
		frappe.set_user("Administrator")
		rule = frappe.get_doc({
			"doctype": "Pricing Rule", "title": title, "apply_on": "Transaction", "price_or_product_discount": "Price",
			"selling": 1, "company": COMPANY, "currency": "CAD", "rate_or_discount": "Discount Percentage",
			"discount_percentage": percent, "coupon_code_based": 1 if code else 0, **values,
		}).insert()
		self.addCleanup(self.remove_promotion, rule.name)
		if code:
			frappe.get_doc(
				doctype="Coupon Code", coupon_name=title, coupon_type="Promotional", coupon_code=code, pricing_rule=rule.name
			).insert()
		frappe.set_user(CASHIER)
		return rule.name

	def remove_promotion(self, rule):
		frappe.db.set_value("Pricing Rule", rule, "disable", 1)
		frappe.clear_document_cache("Pricing Rule", rule)

	def choose(self, rule, cart=None):
		priced = register_discounts.apply_selectable_discount(cart or self.cart(), rule)
		return priced, priced["cart"]

	def test_coupon_discounts_come_off_and_the_sale_can_be_paid(self):
		group = {"apply_on": "Item Group", "item_groups": [{"item_group": "All Item Groups"}]}
		for title, percent, code, total, values in (
			("CFM Vendor's Discount", 10, "CFM10", 9.02, {}),
			("Wholesale Christmas", 50, "WHOLESALE-CHRISTMAS", 5.01, group),
		):
			with self.subTest(title):
				priced, cart = self.choose(self.promotion(title, percent, code, **values))
				self.assertEqual((total, code), (priced["grand_total"], priced["coupon_code"]))
				doc = self.sell(cart)
				self.assertEqual((total, title), (doc.grand_total, doc.coupon_code))
				self.assertEqual(1, frappe.db.get_value("Coupon Code", title, "used"))

	def test_promo_code_field_applies_the_coupon(self):
		self.promotion("Typed Promo", 10, "TYPED10")
		self.assertEqual(9.02, register.apply_coupon(self.cart(), "TYPED10")["grand_total"])

	def test_typed_discount_adds_to_a_coupon_within_the_role_limit(self):
		rule = self.promotion("Half Price", 50, "HALF")
		_, cart = self.choose(rule)
		cart.update(additional_discount_percentage=10, manual_whole_sale=1)
		self.assertEqual(4.51, register.price_cart(cart)["grand_total"])  # 10.02 less 10%, then half
		self.assertEqual(4.51, self.sell(cart).grand_total)
		_, cart = self.choose(rule)
		cart.update(additional_discount_percentage=30, manual_whole_sale=1)
		self.assertRaisesRegex(frappe.ValidationError, "25", register.price_cart, cart)

	def test_a_chosen_discount_replaces_the_one_before(self):
		first, second = self.promotion("First", 10, "FIRST"), self.promotion("Second", 20, "SECOND")
		_, cart = self.choose(first)
		priced, cart = self.choose(second, cart)
		self.assertEqual((8.02, "SECOND"), (priced["grand_total"], cart["coupon_code"]))
		plain = self.promotion("Plain", 15)
		priced, cart = self.choose(plain, cart)
		self.assertEqual((8.52, ""), (priced["grand_total"], cart["coupon_code"]))
		self.remove_promotion(plain)
		priced, cart = self.choose(first, cart)
		self.assertEqual((9.02, 0), (priced["grand_total"], flt(cart.get("manual_sale_discount_percentage"))))

	def test_discounts_come_off_only_when_picked_except_for_their_products(self):
		sale = self.promotion("Friends Discount", 20)
		group = self.promotion("Group Discount", 30, apply_on="Item Group", item_groups=[{"item_group": "All Item Groups"}])
		self.assertEqual(10.02, register.price_cart(self.cart())["grand_total"])
		self.assertEqual(10.02, self.sell().grand_total)
		for rule, total in ((sale, 8.02), (group, 7.01)):
			priced, cart = self.choose(rule)
			self.assertEqual(total, priced["grand_total"])
			self.assertEqual(total, self.sell(cart).grand_total)
		_, cart = self.choose(group)
		priced, cart = self.choose(sale, cart)  # the group's discount goes when another is picked
		self.assertEqual(8.02, priced["grand_total"])

		self.promotion("Product Sale", 50, apply_on="Item Code", items=[{"item_code": ITEM}])
		cart = self.cart()
		cart["items"].append({"item_code": SMALL, "qty": 1, "rate": 4.99})
		lines = register.price_cart(cart)["items"]
		self.assertEqual([(10.02, 5.01), (4.99, 4.99)], [(line["price_list_rate"], line["rate"]) for line in lines])
		self.assertEqual(["Product Sale", ""], [line["promotion_title"] for line in lines])
		edited = self.cart()
		edited["items"][0].update(line_edited=1, line_discount_type="%", discount_percentage=20)
		self.assertEqual("Product Sale", register.price_cart(edited)["items"][0]["promotion_title"])  # the larger discount stays
		self.assertEqual(10.0, self.sell(cart, given=20).grand_total)

	def test_a_product_promotion_with_a_condition_and_an_unused_code_applies_by_itself(self):
		"""The rule as migrated from another till, once Coupon Code Based is unticked."""
		frappe.set_user("Administrator")
		towel = "Web Register Tea Towel"
		frappe.get_doc(
			doctype="Item", item_code=towel, item_group=frappe.db.get_value("Item Group", {"is_group": 0}), stock_uom="Nos", is_stock_item=1
		).insert()
		frappe.get_doc(doctype="Item Price", item_code=towel, price_list="Standard Selling", price_list_rate=26.25).insert()
		stock = frappe.get_doc(
			doctype="Stock Entry", stock_entry_type="Material Receipt", company=COMPANY,
			items=[{"item_code": towel, "qty": 5, "t_warehouse": self.warehouse, "basic_rate": 1}],
		).insert()
		stock.submit()
		rule = self.promotion(
			"Towels Half Price", 50, "TOWELS", coupon_code_based=0, apply_on="Item Code", items=[{"item_code": towel}],
			min_qty=1, apply_discount_on="Net Total",
			condition="(doctype == 'POS Invoice' or (doctype == 'Sales Invoice' and is_pos))"
			" and (doctype != 'Sales Invoice' or not is_backfilled_sale)",
		)
		cart = self.cart(items=[{"item_code": towel, "qty": 1, "rate": 26.25}])
		line = register.price_cart(cart)["items"][0]
		self.assertEqual((26.25, 13.13, "Towels Half Price"), (line["price_list_rate"], line["rate"], line["promotion_title"]))
		doc = self.sell(cart, given=20)
		self.assertEqual((1, 13.13, 13.13), (doc.docstatus, doc.items[0].rate, doc.grand_total))
		self.assertIn(rule, doc.items[0].pricing_rules)

	def test_the_list_has_every_discount_to_pick_and_says_why_not(self):
		def listed(customer=None, **values):
			rows = register_discounts.list_selectable_discounts(self.profile, customer or self.walk_in, **values)
			return {row["title"]: row["reason"] for row in rows}

		self.promotion("Friends Discount", 20)
		product = self.promotion("Product Sale", 50, apply_on="Item Code", items=[{"item_code": ITEM}])
		self.promotion("Old Discount", 10, valid_from="2020-01-01", valid_upto="2020-01-31")
		employees = self.promotion("Employee Discount", 30, applicable_for="Customer", customer=self.customer)
		rows = listed()
		self.assertIsNone(rows["Friends Discount"])
		self.assertNotIn("Product Sale", rows)
		self.assertIn("Ended on", rows["Old Discount"])
		self.assertIn("Only for customer", rows["Employee Discount"])
		self.assertIn("Product Sale", listed(with_products=1))
		self.remove_promotion(product)
		self.assertRaisesRegex(frappe.ValidationError, "not available", self.choose, employees)
		self.assertIsNone(listed(self.customer)["Employee Discount"])
		self.assertEqual(7.01, self.choose(employees, self.cart(customer=self.customer))[0]["grand_total"])

	def test_a_discount_that_takes_nothing_off_is_refused(self):
		rule = self.promotion("Five Or More", 10, "FIVE", min_qty=5)
		self.assertRaisesRegex(frappe.ValidationError, "doesn't apply", self.choose, rule)
		self.assertEqual(45.09, self.choose(rule, self.cart(qty=5))[0]["grand_total"])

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

	# Selling gift cards

	def gift_cart(self, *amounts, items=(), **values):
		lines = [
			{"item_code": "GIFT-CARD", "gift_card": "GC-" + frappe.generate_hash(length=8), "qty": 1, "rate": amount}
			for amount in amounts
		]
		return self.cart(items=[*items, *lines], **values)

	def gift_account(self):
		return frappe.db.get_value("Mode of Payment Account", {"parent": "Gift Card", "company": COMPANY}, "default_account")

	def card(self, code):
		return frappe.db.get_value("Gift Card", {"card_code": code}, ["name", "status", "current_balance", "company"], as_dict=True)

	def test_selling_a_gift_card_owes_it_to_the_customer(self):
		cart = self.gift_cart(50)
		code = cart["items"][0]["gift_card"]
		self.pay(cart, "Cash", 20)
		self.assertIsNone(self.card(code))  # not paid yet
		self.pay(cart, "Cash", 30)
		sale = frappe.get_doc("Sales Invoice", register.submit_sale(cart)["name"])
		self.assertEqual(("Active", 50), (self.card(code).status, gift_cards.get_balance(code)))
		self.assertEqual({self.cash_account: 50, self.gift_account(): -50}, {k: v for k, v in self.ledger(sale.name).items() if v})
		self.assertIn(code, frappe.render_template("retail_store/templates/print/pos_receipt.html", {"doc": sale}))

		spend = self.cart()
		self.assertTrue(self.pay(spend, "Gift Card", 10.02, gift_card=code)["settled"])
		spent = register.submit_sale(spend)["name"]
		self.assertEqual(10.02, self.ledger(spent)[self.gift_account()])
		self.assertEqual(39.98, gift_cards.get_balance(code))

	def charge_gst(self):
		name = "Test GST " + frappe.generate_hash(length=6)
		frappe.set_user("Administrator")
		gst = frappe.get_doc(
			doctype="Account", account_name=name, company=COMPANY, account_type="Tax",
			parent_account=frappe.db.get_value("Account", {"company": COMPANY, "root_type": "Liability", "is_group": 1, "account_name": "Duties and Taxes"}),
		).insert().name
		tax = frappe.get_doc(
			doctype="Sales Taxes and Charges Template", title=name, company=COMPANY,
			taxes=[{"charge_type": "On Net Total", "account_head": gst, "description": "GST", "rate": 5}],
		).insert().name
		frappe.db.set_value("POS Profile", self.profile, "taxes_and_charges", tax)
		frappe.clear_document_cache("POS Profile", self.profile)
		self.addCleanup(frappe.clear_document_cache, "POS Profile", self.profile)
		self.addCleanup(frappe.db.set_value, "POS Profile", self.profile, "taxes_and_charges", None)
		frappe.set_user(CASHIER)
		return gst

	def test_a_blank_tax_still_charges_gst(self):
		gst = self.charge_gst()
		for blank in ("", None):
			self.assertEqual(10.52, register.price_cart(self.cart(taxes_and_charges=blank))["grand_total"])
		sale = self.sell(self.cart(taxes_and_charges=""), given=10.50)
		self.assertEqual(-0.50, self.ledger(sale.name)[gst])

	def test_a_gift_card_has_no_tax_beside_taxed_goods(self):
		gst = self.charge_gst()
		cart = self.gift_cart(100, items=self.cart()["items"])
		self.assertEqual(110.52, register.price_cart(cart)["grand_total"])
		self.pay(cart, "Cash", 110.50)
		sale = frappe.get_doc("Sales Invoice", register.submit_sale(cart)["name"])
		ledger = self.ledger(sale.name)
		self.assertEqual((-0.50, -100), (ledger[gst], ledger[self.gift_account()]))

		from retail_store import goals, sales
		from retail_store.sales_reports import _invoice_rows

		row = next(r for r in sales.get_till_invoices(today()) if r.name == sale.name)
		self.assertEqual(10.02, row.base_net_total)
		self.assertEqual(10.02, next(r for r in _invoice_rows("Sales Invoice", today(), today()) if r.name == sale.name).base_net_total)
		outlet = frappe._dict(name="No Such Outlet", warehouse=self.warehouse)
		goods = frappe.get_all("Sales Invoice Item", filters={"warehouse": self.warehouse, "docstatus": 1, "item_code": ("!=", "GIFT-CARD")}, pluck="base_net_amount")
		self.assertEqual(flt(sum(goods), 2), goals.get_store_sales(outlet, today()))

	def test_coupons_leave_gift_cards_alone(self):
		half = self.promotion("Half Off Items", 50, "HALFITEMS", apply_on="Item Group", item_groups=[{"item_group": "All Item Groups"}])
		cart = self.gift_cart(100, items=self.cart()["items"])
		priced, _cart = self.choose(half, cart)
		self.assertEqual(105.01, priced["grand_total"])  # the item is half price, the card isn't
		whole = self.promotion("Ten Off Sale", 10, "TENSALE")
		cart = self.gift_cart(100, items=self.cart()["items"])
		self.assertRaisesRegex(frappe.ValidationError, "discounted", self.choose, whole, cart)
		typed = {**cart, "coupon_code": "TENSALE", "additional_discount_percentage": 10, "manual_whole_sale": 1}
		self.assertRaisesRegex(frappe.ValidationError, "discounted", register.price_cart, typed)

	def test_gift_card_sales_that_are_refused(self):
		refused = lambda text, step, *args: self.assertRaisesRegex(frappe.ValidationError, text, step, *args)
		cart = self.gift_cart(50)
		line = cart["items"][0]
		refused("number of the gift card", register.price_cart, self.cart(items=[{**line, "gift_card": ""}]))
		refused("letters, digits", register.price_cart, self.cart(items=[{**line, "gift_card": "<b>1234"}]))
		refused("line of its own", register.price_cart, self.cart(items=[{**line, "qty": 2}]))
		refused("twice", register.price_cart, self.cart(items=[line, line]))
		refused("discounted", register.price_cart, {**cart, "additional_discount_percentage": 10})
		refused("discounted", register.price_cart, {**cart, "items": [line, *self.cart()["items"]], "discount_amount": 2})
		refused("on account", register.submit_sale, {**cart, "customer": self.customer}, 1)
		refused("on layaway", layaway.create_layaway, self.profile, self.customer, [line])
		# A line discount sent by a changed page is ignored.
		priced = register.price_cart(self.cart(items=[{**line, "line_edited": 1, "discount_percentage": 50}]))
		self.assertEqual(50, priced["grand_total"])

		self.pay(cart, "Cash", 50)
		register.submit_sale(cart)
		refused("already in use", register.price_cart, self.cart(items=[line]))
		refused("already in use", gift_card_sales.check_new_card, line["gift_card"], COMPANY)
		pay_by_card = lambda cart, amount: self.pay(cart, "Gift Card", amount, gift_card=line["gift_card"])
		refused("another gift card", pay_by_card, self.gift_cart(20), 20)
		other = self.gift_cart(20, items=self.cart()["items"])
		self.pay(other, "Gift Card", 10.02, gift_card=line["gift_card"])
		refused("another gift card", pay_by_card, other, 5)

	def test_an_unused_gift_card_can_be_returned_and_sold_again(self):
		cart = self.gift_cart(50)
		code = cart["items"][0]["gift_card"]
		self.pay(cart, "Cash", 50)
		sale = frappe.get_doc("Sales Invoice", register.submit_sale(cart)["name"])
		ret = register.submit_sale(self.returning(sale))["name"]
		self.assertEqual(("Cancelled", 0), (self.card(code).status, gift_cards.get_balance(code)))
		self.assertEqual((50, -50), (self.ledger(ret)[self.gift_account()], self.ledger(ret)[self.cash_account]))

		again = self.cart(items=[{**cart["items"][0], "rate": 30}])
		self.pay(again, "Cash", 30)
		sale = frappe.get_doc("Sales Invoice", register.submit_sale(again)["name"])
		self.assertEqual(("Active", 30), (self.card(code).status, gift_cards.get_balance(code)))

		spend = self.cart()
		self.pay(spend, "Gift Card", 10.02, gift_card=code)
		register.submit_sale(spend)
		self.assertRaisesRegex(frappe.ValidationError, "can't be taken back", register.submit_sale, self.returning(sale))
		frappe.set_user("Administrator")
		self.assertRaisesRegex(frappe.ValidationError, "can't be taken back", frappe.get_doc("Sales Invoice", sale.name).cancel)

	def test_cancelling_takes_the_card_back(self):
		cart = self.gift_cart(50)
		code = cart["items"][0]["gift_card"]
		self.pay(cart, "Cash", 50)
		sale = frappe.get_doc("Sales Invoice", register.submit_sale(cart)["name"])
		ret = register.submit_sale(self.returning(sale))["name"]
		frappe.set_user("Administrator")
		frappe.get_doc("Sales Invoice", ret).cancel()
		self.assertEqual(("Active", 50), (self.card(code).status, gift_cards.get_balance(code)))
		frappe.get_doc("Sales Invoice", sale.name).cancel()
		self.assertEqual(("Cancelled", 0), (self.card(code).status, gift_cards.get_balance(code)))

	def test_a_gift_card_earns_no_loyalty_points(self):
		from retail_store import loyalty

		cart = self.gift_cart(50, items=self.cart()["items"], customer=self.customer)
		self.pay(cart, "Cash", 60)
		name = register.submit_sale(cart)["name"]
		entry = frappe._dict(invoice_type="Sales Invoice", invoice=name, loyalty_points=60, precision=lambda field: 2)
		loyalty.earn_on_pre_tax_amount(entry)
		self.assertEqual((10.02, 10), (entry.purchase_amount, entry.loyalty_points))

	def test_a_sale_paid_by_gift_card_can_be_cancelled(self):
		cart = self.gift_cart(50)
		code = cart["items"][0]["gift_card"]
		self.pay(cart, "Cash", 50)
		register.submit_sale(cart)
		spend = self.cart()
		self.pay(spend, "Gift Card", 10.02, gift_card=code)
		name = register.submit_sale(spend)["name"]
		frappe.set_user("Administrator")
		frappe.get_doc("Sales Invoice", name).cancel()
		self.assertEqual(50, gift_cards.get_balance(code))

	def test_only_managers_issue_a_gift_card_without_a_sale(self):
		code = "GIFT-" + frappe.generate_hash(length=8).upper()
		scanned = f"https://example.com/gift-certificate-redeem?code={code}"
		self.assertRaisesRegex(frappe.PermissionError, "Only a manager", gift_cards.issue_gift_card, scanned, 25, COMPANY)
		self.assertFalse(gift_cards.list_gift_cards()["can_issue"])
		frappe.set_user("Administrator")
		manager = frappe.get_doc(doctype="User", email=frappe.generate_hash(length=8) + "@example.com", first_name="M", send_welcome_email=0)
		manager.append("roles", {"role": "Store Manager"})
		manager.append("roles", {"role": "Employee"})
		frappe.set_user(manager.insert().name)
		self.assertTrue(gift_cards.list_gift_cards()["can_issue"])
		issued = gift_cards.issue_gift_card(scanned, 25, COMPANY)
		self.assertEqual((code, 25), (issued["card_code"], issued["balance"]))
		self.assertRaisesRegex(frappe.ValidationError, "already in use", gift_cards.issue_gift_card, code, 25, COMPANY)
		journal = frappe.db.get_value("Gift Card Entry", {"gift_card": code}, "reference_name")
		given = frappe.db.get_value("Account", {"company": COMPANY, "account_name": "Gift Cards Given"})
		self.assertEqual({given: 25, self.gift_account(): -25}, self.ledger(journal))
		self.assertEqual(code, gift_cards.lookup_gift_card(scanned)["card_code"])

	def test_the_gift_card_list_has_every_card_on_its_pages(self):
		frappe.set_user("Administrator")
		prefix = frappe.generate_hash(length=8)
		for n in range(5):
			gift_cards.issue_gift_card(f"{prefix}-{n}", 10 + n, company=COMPANY)
		pages = [gift_cards.list_gift_cards(prefix, start=start, limit=2) for start in (0, 2, 4)]
		self.assertEqual([5, 5, 5], [page["total"] for page in pages])
		cards = {row.card_code: row.current_balance for page in pages for row in page["rows"]}
		self.assertEqual({f"{prefix}-{n}": 10 + n for n in range(5)}, cards)
		self.assertEqual(4, gift_cards.list_gift_cards(prefix, start=90, limit=2)["start"])
		self.assertEqual(([], 0), tuple(gift_cards.list_gift_cards("no such card")[key] for key in ("rows", "total")))

	# Return

	def test_return_gives_the_rounded_cash_back(self):
		sale = self.sell()
		refund = frappe.get_doc("Sales Invoice", register.process_return("Sales Invoice", sale.name, self.profile)["name"])
		refund.submit()
		self.assertEqual((1, 1), (refund.is_pos, refund.is_created_using_pos))
		self.assertEqual(-10, self.ledger(refund.name)[self.cash_account])

	def returning(self, sale, qty=1, line=0, refund_mode="Cash", **values):
		"""A cart that brings back one line of a sale."""
		return self.cart(**{
			"items": [],
			"exchange": {"original": sale.name, "return_items": [{"row": sale.items[line].name, "qty": qty}], "refund_mode": refund_mode},
			**values,
		})

	def small(self, qty=1):
		return [{"item_code": SMALL, "qty": qty, "rate": 4.99}]

	def clearing(self):
		return self.balance(exchange.exchange_account_for(COMPANY))

	def balance(self, account):
		return flt(frappe.db.sql("select sum(debit-credit) from `tabGL Entry` where account=%s", account)[0][0], 2)

	def test_refund_only(self):
		sale = self.sell(self.cart(qty=3), given=30.05)  # 30.06
		cart = self.returning(sale, qty=2)
		preview = register.price_cart(cart)["exchange"]
		self.assertEqual((20.04, 0, 20.04), (preview["credit"], preview["applied"], preview["refund"]))
		result = register.submit_sale(cart)
		doc = frappe.get_doc("Sales Invoice", result["name"])
		self.assertEqual((1, sale.name, -20.05, 0), (doc.docstatus, doc.return_against, doc.grand_total, doc.outstanding_amount))
		self.assertEqual({"mode_of_payment": "Cash", "amount": 20.05}, result["exchange"]["refund"])
		ledger = self.ledger(doc.name)
		self.assertEqual(-20.05, ledger[self.cash_account])
		self.assertEqual(0.01, ledger[cash_rounding.get_round_off_account(COMPANY)])
		# Only one is left, and then none.
		source = exchange.get_return_source(sale.name, self.profile)
		self.assertEqual([1], [row["returnable_qty"] for row in source["items"]])
		self.assertRaisesRegex(frappe.ValidationError, "can still be returned", register.submit_sale, self.returning(sale, qty=2))
		register.submit_sale(self.returning(sale))
		self.assertRaisesRegex(frappe.ValidationError, "already been fully returned", register.submit_sale, self.returning(sale))

	def test_exchange_for_something_dearer_collects_the_difference(self):
		sale = self.sell(self.cart(items=self.small()), given=5)
		cart = self.returning(sale, items=self.cart()["items"], refund_mode=None)
		priced = register.price_cart(cart)
		self.assertEqual((5.03, 4.99, 0), (priced["remaining"], priced["exchange_credit"], priced["exchange"]["refund"]))
		self.assertRaisesRegex(frappe.ValidationError, "unpaid", register.submit_sale, cart)
		self.assertTrue(self.pay(cart, "Cash", 20)["settled"])
		result = register.submit_sale(cart)
		self.assertEqual(14.95, result["change"])
		new = frappe.get_doc("Sales Invoice", result["name"])
		back = frappe.get_doc("Sales Invoice", result["exchange"]["return_invoice"])
		self.assertEqual((0, 0, "Paid"), (new.outstanding_amount, back.outstanding_amount, new.status))
		self.assertEqual((back.name, new.name), (new.retail_exchange_ref, back.retail_exchange_ref))
		self.assertEqual(5.05, self.ledger(new.name)[self.cash_account])
		self.assertEqual(0, self.clearing())
		frappe.set_user("Administrator")
		new.cancel()  # the two sales don't block each other

	def test_exchange_for_something_cheaper_refunds_the_difference(self):
		sale = self.sell()
		cart = self.returning(sale, items=self.small(), refund_mode=None)
		self.assertRaisesRegex(frappe.ValidationError, "Choose how to refund", register.submit_sale, cart)
		cart["exchange"]["refund_mode"] = "Cash"
		result = register.submit_sale(cart)
		self.assertEqual({"mode_of_payment": "Cash", "amount": 5.05}, result["exchange"]["refund"])  # 5.03
		self.assertEqual(-5.05, self.ledger(result["exchange"]["return_invoice"])[self.cash_account])
		self.assertEqual(0, self.clearing())

	def test_even_exchange_needs_no_payment(self):
		sale = self.sell()
		result = register.submit_sale(self.returning(sale, items=self.cart()["items"], refund_mode=None))
		self.assertIsNone(result["exchange"]["refund"])
		self.assertEqual(0, self.clearing())
		rows = {row["mode_of_payment"] for row in close_preview.expected_rows(frappe.get_doc("POS Opening Entry", self.opening))}
		self.assertNotIn(exchange.EXCHANGE_MODE, rows)

	def test_partial_return_takes_back_its_share_of_a_dollar_discount(self):
		sale = self.sell(self.cart(qty=2, discount_amount=2), given=18.05)  # 18.04
		for _half in range(2):
			self.assertEqual(9.02, register.price_cart(self.returning(sale))["exchange"]["credit"])
			self.assertEqual(-9, register.submit_sale(self.returning(sale))["grand_total"])  # in cash

	def test_the_same_item_on_two_lines_returns_the_chosen_line(self):
		line = self.cart()["items"][0]
		sale = self.sell(self.cart(items=[line, {**line, "line_edited": 1, "line_discount_type": "%", "discount_percentage": 10}]), given=19.05)
		self.assertEqual(-9, register.submit_sale(self.returning(sale, line=1))["grand_total"])
		self.assertEqual([1, 0], [row["returnable_qty"] for row in exchange.get_return_source(sale.name, self.profile)["items"]])
		self.assertRaisesRegex(frappe.ValidationError, "can still be returned", register.submit_sale, self.returning(sale, line=1))

	def test_refund_to_a_gift_card_and_to_store_credit(self):
		frappe.set_user("Administrator")
		code = frappe.generate_hash(length=8)
		card = gift_cards.issue_gift_card(code, 6, company=COMPANY)["name"]
		frappe.set_user(CASHIER)
		cart = self.cart(qty=2, customer=self.customer)
		self.pay(cart, "Gift Card", 6, gift_card=code)
		self.assertTrue(self.pay(cart, "Cash", 14.05)["settled"])
		sale = frappe.get_doc("Sales Invoice", register.submit_sale(cart)["name"])
		self.assertRaisesRegex(
			frappe.ValidationError, "was paid with", register.submit_sale, self.returning(sale, refund_mode="Gift Card", customer=self.customer)
		)
		cart = self.returning(sale, items=self.small(), refund_mode="Gift Card", customer=self.customer)
		register.submit_sale(cart)
		self.assertEqual(5.03, gift_cards.get_balance(card))
		mode = store_credit.get_mode_of_payment()
		register.submit_sale(self.returning(sale, refund_mode=mode, customer=self.customer))
		self.assertEqual(10.02, store_credit.get_balance(self.customer, COMPANY))
		self.assertRaisesRegex(frappe.ValidationError, "Choose how to refund", register.submit_sale, self.returning(self.sell(), refund_mode=CARD))
		self.assertRaisesRegex(frappe.ValidationError, "Choose how to refund", register.submit_sale, self.returning(self.sell(), refund_mode=mode))

	def test_history_says_what_can_be_returned(self):
		sale = self.sell(self.cart(qty=2), given=20.05)
		rows = lambda: {row.name: row for row in register.sales_history(limit=50)["rows"]}
		self.assertTrue(rows()[sale.name].can_return and rows()[sale.name].till_return)
		refund = register.submit_sale(self.returning(sale))["name"]
		self.assertEqual("Partly returned", rows()[sale.name].status_label)
		self.assertFalse(rows()[refund].get("can_return"))
		register.submit_sale(self.returning(sale))
		self.assertFalse(rows()[sale.name].can_return)

	# Prices and discounts

	def test_line_note_price_and_discount_are_saved(self):
		line = {**self.cart()["items"][0], "note": "Gift wrap", "line_edited": 1, "line_discount_type": "$", "discount_amount": 1.02}
		sale = self.sell(self.cart(items=[line]), given=9)
		self.assertEqual(("Gift wrap", 10.02, 9, 9), (sale.items[0].retail_line_note, sale.items[0].price_list_rate, sale.items[0].rate, sale.grand_total))

	def test_a_changed_page_cannot_get_past_the_discount_limit(self):
		with self.change_settings("Retail Store Settings", {"max_discount_employee": 10}):
			for values in (
				{"items": [{"item_code": ITEM, "qty": 1, "rate": 1}]},
				{"items": [{"item_code": ITEM, "qty": 1, "rate": 10.02, "discount_percentage": 50}]},
				{"additional_discount_percentage": 50},
				{"discount_amount": 6},
				{"coupon_code": "NO-SUCH-CODE", "additional_discount_percentage": 50},
			):
				with self.subTest(values=values):
					self.assertRaises(frappe.ValidationError, register.price_cart, self.cart(**values))

	# Drawer and receipt

	def test_cashier_records_cash_only_on_their_own_register(self):
		frappe.set_user("Administrator")
		reason = frappe.get_doc("Till Cash Reason", {"direction": "Out", "reason_name": ["not like", "Other%"]})
		reason.append("default_accounts", {"company": COMPANY, "contra_account": frappe.db.get_value("Account", {"company": COMPANY, "root_type": "Expense", "is_group": 0})})
		reason.save()
		reason = reason.name
		frappe.set_user(CASHIER)
		movement = till_cash.record_till_cash_movement(self.opening, "Out", 5, reason, "Stamps")
		self.assertTrue(movement)
		frappe.db.set_value("POS Opening Entry", self.opening, "user", "Administrator")
		try:
			self.assertRaises(frappe.PermissionError, till_cash.record_till_cash_movement, self.opening, "Out", 5, reason, "Stamps")
		finally:
			frappe.db.set_value("POS Opening Entry", self.opening, "user", CASHIER)

	def test_receipt_prints_and_is_emailed(self):
		sale = self.sell(self.cart(additional_discount_percentage=10), given=9)
		html = frappe.get_print("Sales Invoice", sale.name, print_format="Retail POS Receipt Sales Invoice")
		for text in (sale.name, "$9.02", "$10.02", "$-1.00", "-0.02"):
			self.assertIn(text, html)
		self.assertRaisesRegex(frappe.ValidationError, "Add an email", register.email_receipt, sale.name)
		self.assertEqual("ann@example.com", register.email_receipt(sale.name, "ann@example.com")["email"])

	# Parked sales

	def test_a_paid_draft_can_be_continued_as_it_was_entered(self):
		line = {**self.cart()["items"][0], "line_edited": 1, "line_discount_type": "%", "discount_percentage": 10, "note": "Blue"}
		cart = self.cart(items=[line])
		self.pay(cart, "Cash", 4)
		saved = register.retrieve_sale(cart["name"], "browser-1")
		again = {**saved["cart"], "name": saved["name"], "payments": saved["payments"]}
		self.assertEqual((line["note"], 10), (again["items"][0]["note"], again["items"][0]["discount_percentage"]))
		self.assertTrue(self.pay(again, "Cash", 5)["settled"])
		self.assertFalse(frappe.get_doc("Sales Invoice", register.submit_sale(again)["name"]).retail_cart)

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

	def second_cashier(self):
		name = "web-register-second@example.com"
		if not frappe.db.exists("User", name):
			frappe.set_user("Administrator")
			user = frappe.get_doc(doctype="User", email=name, first_name="Second", send_welcome_email=0)
			user.append("roles", {"role": "Sales Associate"})
			user.append("roles", {"role": "Employee"})
			user.insert()
			profile = frappe.get_doc("POS Profile", self.profile)
			profile.append("applicable_for_users", {"user": name, "default": 1})
			profile.save()
			frappe.set_user(CASHIER)
		return name

	def test_closing_counts_a_colleagues_sales_on_the_register(self):
		def expected():
			opening = frappe.get_doc("POS Opening Entry", self.opening)
			return next(row["expected_amount"] for row in close_preview.expected_rows(opening) if row["is_cash"])

		second = self.second_cashier()
		before = expected()
		own = self.sell(given=20)
		frappe.set_user(second)
		shared = self.sell(given=20)
		frappe.set_user(CASHIER)
		self.assertEqual(20, flt(expected() - before, 2))

		# ERPNext's own form gets the same sales.
		opening = frappe.get_doc("POS Opening Entry", self.opening)
		form = shared_closing.get_invoices(str(opening.period_start_date), now(), self.profile, CASHIER)
		self.assertLessEqual({own.name, shared.name}, {row["name"] for row in form["invoices"]})

		# A closing without the colleague's sale is refused.
		partial = shared_closing.make_closing_entry(opening)
		partial.sales_invoices = [row for row in partial.sales_invoices if row.sales_invoice != shared.name]
		partial.validate_sales_invoices()
		with self.assertRaisesRegex(frappe.ValidationError, shared.name):
			partial.validate_session_invoices_are_included()

		amount = expected()
		cash.close_register(self.opening, cash_amounts={"Cash": amount})
		closing = frappe.get_last_doc("POS Closing Entry", {"pos_opening_entry": self.opening})
		row = next(row for row in closing.payment_reconciliation if row.mode_of_payment == "Cash")
		self.assertEqual((1, CASHIER, amount, 0), (closing.docstatus, closing.user, row.expected_amount, row.difference))
		self.assertEqual(
			flt(sum(row.grand_total for row in closing.sales_invoices), 2), flt(closing.grand_total, 2)
		)
		for sale in (own, shared):
			self.assertEqual(closing.name, frappe.db.get_value("Sales Invoice", sale.name, "pos_closing_entry"))

	def test_closing_expects_what_is_in_the_drawer(self):
		opening = frappe.get_doc("POS Opening Entry", self.opening)
		before = next(row["expected_amount"] for row in close_preview.expected_rows(opening) if row["is_cash"])
		self.sell(given=20)
		layaway.create_layaway(self.profile, self.customer, self.cart()["items"], 5, "Cash")
		parked = register.park_sale(self.cart())["name"]
		opening = frappe.get_doc("POS Opening Entry", self.opening)
		expected = next(row["expected_amount"] for row in close_preview.expected_rows(opening) if row["is_cash"])
		self.assertEqual(15, flt(expected - before, 2))
		result = cash.close_register(self.opening, cash_amounts={"Cash": expected})
		closing = frappe.get_last_doc("POS Closing Entry", {"pos_opening_entry": self.opening})
		self.assertEqual(1, closing.docstatus, result)
		row = next(row for row in closing.payment_reconciliation if row.mode_of_payment == "Cash")
		self.assertEqual((expected, 0), (row.expected_amount, row.difference))
		self.assertFalse(frappe.db.exists("Sales Invoice", parked))
		self.assertEqual(today(), str(closing.posting_date))
