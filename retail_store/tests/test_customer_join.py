"""Customers add themselves to the sale on the customer display. Needs a site."""

import unittest

try:
	import frappe
except ImportError as error:
	raise unittest.SkipTest("needs a bench") from error

from retail_store.pos import customer_join as join
from retail_store.pos import register
from retail_store.tests import test_web_register as web


class TestCustomerJoin(web.TestWebRegister):
	"""Uses the store and register of the register tests, not the tests themselves."""

	def setUp(self):
		super().setUp()
		mark = frappe.generate_hash(length=8)
		self.key = "sale-" + mark
		self.email = f"ana-{mark}@example.com"
		self.phone = "403" + str(int(mark, 16))[-7:].zfill(7)
		frappe.set_user("Administrator")
		self.ana = self.add("Ana Silva", self.email, f"({self.phone[:3]}) {self.phone[3:6]}-{self.phone[6:]}")
		frappe.set_user(web.CASHIER)
		self.show()

	def add(self, name, email=None, phone=None, **values):
		return frappe.get_doc(
			doctype="Customer", customer_name=name, customer_type="Individual", email_id=email, mobile_no=phone, **values
		).insert().name

	def show(self, **values):
		register.price_cart(self.cart(sale_key=self.key, **values))
		return self.shown()

	def shown(self):
		return register.get_customer_display(self.profile)

	def find(self, contact, key=None):
		return join.find_me(self.profile, key or self.key, contact)

	def add_me(self, first="Bo", last="Chan", email=None, phone="5875550188"):
		return join.add_me(self.profile, self.key, first, last, email or f"{frappe.generate_hash(length=8)}@example.com", phone)

	def waiting(self):
		return join.get_waiting_customer(self.profile, self.key)

	def test_the_display_shows_a_first_name_only(self):
		shown = self.shown()
		self.assertEqual((False, True, ""), (shown["has_customer"], shown["can_join"], shown["customer_first_name"]))
		shown = self.show(customer=self.ana)
		self.assertEqual((True, False, "Ana"), (shown["has_customer"], shown["can_join"], shown["customer_first_name"]))
		self.assertNotIn("Silva", frappe.as_json(shown))

	def test_a_customer_chosen_before_the_first_product_shows(self):
		join.show_empty_sale(self.profile, self.key, self.ana)
		self.assertEqual("Ana", self.shown()["customer_first_name"])
		join.show_empty_sale(self.profile, "sale-2")
		shown = self.shown()
		self.assertEqual(([], True, "sale-2"), (shown["items"], shown["can_join"], shown["sale_key"]))

	def test_a_saved_sale_takes_the_new_customers_name(self):
		cart = self.cart(qty=2)
		name = self.pay(cart, "Cash", 5)["name"]
		doc = register._build_invoice({**cart, "customer": self.ana}, draft_name=name)
		self.assertEqual("Ana Silva", doc.customer_name)

	def test_a_returning_customer_joins_by_phone_or_email(self):
		for contact in (self.phone, "+1 " + self.phone, self.email.upper()):
			self.assertEqual({"joined": True, "first_name": "Ana"}, self.find(contact))
			self.assertEqual({"customer": self.ana, "customer_name": "Ana Silva"}, self.waiting())
			self.assertEqual("Ana", self.shown()["customer_first_name"])
			self.show(customer=self.ana)  # the register took the customer
			self.assertIsNone(self.waiting())
			self.assertTrue(self.show()["can_join"])

	def test_nothing_is_told_about_others(self):
		self.assertEqual({"joined": False}, self.find("4039990000"))
		for part in ("Ana", self.phone[:6], self.email.split("@")[0], "%", ""):
			self.assertEqual(["error"], list(self.find(part)))
		frappe.set_user("Administrator")
		self.add("Carl Silva", None, self.phone)
		frappe.set_user(web.CASHIER)
		answer = self.find(self.phone)
		self.assertEqual(["error"], list(answer))
		self.assertNotIn("Carl", answer["error"])
		self.assertIsNone(self.waiting())

	def test_a_new_customer_needs_all_four(self):
		for wrong in ({"first": " "}, {"last": ""}, {"email": "bo@"}, {"phone": "5550188"}, {"phone": ""}):
			self.assertEqual(["error"], list(self.add_me(**wrong)), wrong)
		self.assertIsNone(self.waiting())
		email = f"{frappe.generate_hash(length=8)}@example.com"
		self.assertEqual({"joined": True, "first_name": "Bo"}, self.add_me(email=email))
		made = frappe.get_doc("Customer", self.waiting()["customer"])
		self.assertEqual(("Bo Chan", email, "5875550188"), (made.customer_name, made.email_id, made.mobile_no))

	def test_nobody_is_added_twice(self):
		self.assertEqual("Ana", self.add_me("Anna", "Silva", self.email)["first_name"])
		self.assertEqual(self.ana, self.waiting()["customer"])
		self.assertEqual("Ana", self.add_me("ana", "silva", phone=self.phone)["first_name"])
		self.assertEqual(self.ana, self.waiting()["customer"])
		# Someone else of the same household is a customer of their own.
		self.assertEqual("Bo", self.add_me(phone=self.phone)["first_name"])
		self.assertNotEqual(self.ana, self.waiting()["customer"])

	def test_only_the_sale_on_the_screen_can_be_joined(self):
		with self.assertRaises(frappe.ValidationError):
			self.find(self.email, "sale-9")
		self.show(customer=self.ana)
		with self.assertRaises(frappe.ValidationError):
			self.add_me()
		self.pay(self.cart(qty=2, sale_key=self.key), "Cash", 5)
		with self.assertRaises(frappe.ValidationError):
			self.find(self.email)

	def test_the_walk_in_customer_cant_be_found(self):
		frappe.set_user("Administrator")
		contact = frappe.get_doc(
			doctype="Contact", first_name="Walk", email_ids=[{"email_id": "walkin@example.com", "is_primary": 1}],
			links=[{"link_doctype": "Customer", "link_name": self.walk_in}],
		).insert()
		frappe.db.set_value("Customer", self.walk_in, {"customer_primary_contact": contact.name, "email_id": "walkin@example.com"})
		frappe.set_user(web.CASHIER)
		self.assertEqual({"joined": False}, self.find("walkin@example.com"))


# Only this file's tests, not the register's own again.
for name in dir(web.TestWebRegister):
	if name.startswith("test_") and name not in TestCustomerJoin.__dict__:
		setattr(TestCustomerJoin, name, None)
