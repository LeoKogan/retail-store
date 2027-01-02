"""Receiving suppliers' deliveries on a site: who may do what, orders, costs and the stock afterwards."""

import unittest
import unittest.mock

try:
	import frappe
	from frappe.tests import IntegrationTestCase
except ImportError as error:
	raise unittest.SkipTest("needs a bench") from error

from frappe.utils import flt, nowdate

ASSOCIATE, MANAGER, CUSTOMER = "receive-associate@example.com", "receive-manager@example.com", "receive-customer@example.com"


class TestReceiving(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		from retail_store import receiving

		cls.api = receiving
		cls.company = frappe.db.get_default("company") or frappe.get_all("Company", pluck="name")[0]
		frappe.db.set_single_value("Retail Store Settings", "outlet_warehouse_group", None)
		cls.stores, cls.warehouses = [], []
		for name in ("Receive West", "Receive South"):
			warehouse = frappe.get_doc({"doctype": "Warehouse", "warehouse_name": name, "company": cls.company}).insert().name
			cls.warehouses.append(warehouse)
			cls.stores.append(
				frappe.get_doc({"doctype": "Store Outlets", "outlet_name": name, "warehouse": warehouse}).insert(ignore_mandatory=True).name
			)
		for user, role in ((ASSOCIATE, "Sales Associate"), (MANAGER, "Store Manager"), (CUSTOMER, "Customer")):
			if not frappe.db.exists("User", user):
				doc = frappe.get_doc({"doctype": "User", "email": user, "first_name": role, "send_welcome_email": 0})
				doc.append("roles", {"role": role})
				doc.insert(ignore_permissions=True)
		for group in ("Receive Wholesale", "Consignor"):
			if not frappe.db.exists("Supplier Group", group):
				frappe.get_doc({"doctype": "Supplier Group", "supplier_group_name": group}).insert()
		cls.supplier = cls.make_supplier("Receive Maker", "Receive Wholesale")
		cls.consignor = cls.make_supplier("Receive Consignor", "Consignor")
		if not frappe.db.exists("UOM", "Receive Box"):
			frappe.get_doc({"doctype": "UOM", "uom_name": "Receive Box", "must_be_whole_number": 1}).insert()
		cls.mug = cls.make_item("RECEIVE-MUG", barcodes=[{"barcode": "RCV0001"}], supplier_items=[{"supplier": cls.supplier, "supplier_part_no": "MK-77"}])
		cls.card = cls.make_item("RECEIVE-CARD", uoms=[{"uom": "Receive Box", "conversion_factor": 12}], supplier_items=[{"supplier": cls.supplier}])
		# Imported products have their supplier as the default supplier only.
		cls.soap = cls.make_item("RECEIVE-SOAP", item_defaults=[{"company": cls.company, "default_supplier": cls.supplier}])
		cls.other = cls.make_supplier("Receive Other", "Receive Wholesale")
		cls.lamp = cls.make_item("RECEIVE-LAMP", barcodes=[{"barcode": "RCV0002"}], supplier_items=[{"supplier": cls.other}])
		cls.vase = cls.make_item("RECEIVE-VASE", barcodes=[{"barcode": "RCV0003"}])

	@classmethod
	def make_supplier(cls, name, group):
		return frappe.get_doc({"doctype": "Supplier", "supplier_name": name, "supplier_group": group}).insert().name

	@classmethod
	def make_item(cls, code, **values):
		return frappe.get_doc({
			"doctype": "Item", "item_code": code, "item_name": code.title(), "stock_uom": "Nos", "is_stock_item": 1,
			"item_group": frappe.db.get_value("Item Group", {"is_group": 0}, "name"), **values,
		}).insert().name  # fmt: skip

	def setUp(self):
		frappe.db.savepoint("receive_test")
		self.addCleanup(self.undo)
		frappe.set_user(MANAGER)

	def undo(self):
		frappe.set_user("Administrator")
		frappe.db.rollback(save_point="receive_test")
		frappe.clear_cache()

	def order(self, *lines, **values):
		"""A submitted Purchase Order. lines: (item, qty, rate, {more})"""
		user = frappe.session.user
		frappe.set_user("Administrator")
		doc = frappe.get_doc({
			"doctype": "Purchase Order", "supplier": self.supplier, "company": self.company, "schedule_date": nowdate(),
			"items": [
				{"item_code": item, "qty": qty, "rate": rate, "warehouse": self.warehouses[0], "schedule_date": nowdate(), **more}
				for item, qty, rate, more in lines
			], **values,
		}).insert()  # fmt: skip
		doc.submit()
		frappe.set_user(user)
		return doc.name

	def save(self, *lines, **values):
		"""lines: (item, qty) or (item, qty, cost)"""
		values = {"store": self.stores[0], "supplier": self.supplier, "receiving_id": frappe.generate_hash(length=12), **values}
		rows = [dict(zip(("item_code", "qty", "rate"), line, strict=False)) for line in lines]
		return self.api.save_delivery(lines=frappe.as_json(rows), **values)

	def stock(self, item, store=0):
		return flt(frappe.db.get_value("Bin", {"item_code": item, "warehouse": self.warehouses[store]}, "actual_qty"))

	def line(self, delivery, item):
		return next(line for line in delivery["lines"] if line["item_code"] == item)

	def test_manager_receives_without_an_order(self):
		done = self.save((self.mug, 5, 4.5), (self.soap, 2, 0), complete=1, note="INV-1")
		self.assertEqual((done["docstatus"], done["note"]), (1, "INV-1"))
		self.assertEqual((self.stock(self.mug), self.stock(self.soap), self.stock(self.mug, 1)), (5, 2, 0))
		cost = frappe.db.get_value("Bin", {"item_code": self.mug, "warehouse": self.warehouses[0]}, "valuation_rate")
		self.assertEqual(flt(cost, 2), 4.5)
		self.assertEqual(self.line(done, self.soap)["rate"], 0)
		rows = self.api.list_deliveries("received", store=self.stores[0])["rows"]
		self.assertEqual([(r.name, r.products, r.pieces) for r in rows], [(done["name"], 2, 7)])
		self.assertFalse(self.api.list_deliveries("received", store=self.stores[1])["rows"])

	def test_associate_saves_and_manager_completes(self):
		self.save((self.mug, 1, 3), complete=1)
		frappe.set_user(ASSOCIATE)
		found = self.api.find_products("RCV0001", self.supplier, self.stores[0])
		self.assertTrue(found["exact"])
		self.assertNotIn("rate", found["rows"][0])
		with self.assertRaises(frappe.PermissionError):
			self.save((self.mug, 4), complete=1)
		# A cost sent by someone who may not set costs is ignored.
		draft = self.save((self.mug, 4, 999), (self.soap, 2, 999))
		self.assertEqual(self.stock(self.mug), 1)
		self.assertNotIn("rate", draft["lines"][0])
		self.assertNotIn("currency", draft)
		for method in (self.api.cancel_delivery,):
			with self.assertRaises(frappe.PermissionError):
				method(draft["name"])

		frappe.set_user(MANAGER)
		draft = self.api.get_delivery(draft["name"])
		self.assertEqual((self.line(draft, self.mug)["rate"], self.line(draft, self.soap)["rate"]), (3, None))
		keep = {"name": draft["name"], "modified": draft["modified"]}
		with self.assertRaisesRegex(frappe.ValidationError, "Enter the cost first"):
			self.save((self.mug, 4, 3), (self.soap, 2, None), complete=1, **keep)
		frappe.db.set_value("Purchase Receipt", draft["name"], "modified", draft["modified"], update_modified=False)
		self.save((self.mug, 4, 3), (self.soap, 2, 1.25), complete=1, **keep)
		self.assertEqual((self.stock(self.mug), self.stock(self.soap)), (5, 2))

	def test_part_of_an_order_then_the_rest(self):
		order = self.order((self.mug, 10, 4, {}), (self.card, 2, 24, {"uom": "Receive Box", "conversion_factor": 12}))
		expected = [r for r in self.api.list_orders(store=self.stores[0])["rows"] if r.name == order]
		self.assertEqual([(r.products, r.pieces) for r in expected], [(2, 34)])
		frappe.set_user(ASSOCIATE)
		start = self.api.start_order(order, self.stores[0])
		self.assertEqual([(line["item_code"], line["ordered"], line["qty"]) for line in start["lines"]], [(self.mug, 10, 0), (self.card, 24, 0)])
		draft = self.save((self.mug, 6), (self.card, 12), order=order)
		self.assertEqual(self.api.start_order(order, self.stores[0])["drafts"], [draft["name"]])

		frappe.set_user(MANAGER)
		draft = self.api.get_delivery(draft["name"])
		self.assertEqual((self.line(draft, self.card)["ordered"], self.line(draft, self.card)["rate"]), (24, 2))
		lines = [(line["item_code"], line["qty"], line["rate"]) for line in draft["lines"]]
		self.save(*lines, name=draft["name"], modified=draft["modified"], order=order, complete=1)
		self.assertEqual((self.stock(self.mug), self.stock(self.card)), (6, 12))
		self.assertEqual(frappe.get_all("Purchase Order Item", {"parent": order}, pluck="received_qty", order_by="idx"), [6, 1])

		left = self.api.start_order(order, self.stores[0])
		self.assertEqual([line["ordered"] for line in left["lines"]], [4, 12])
		self.save((self.mug, 4, 4), (self.card, 12, 2), order=order, complete=1)
		self.assertEqual(frappe.db.get_value("Purchase Order", order, "per_received"), 100)
		self.assertNotIn(order, [r.name for r in self.api.list_orders()["rows"]])
		with self.assertRaisesRegex(frappe.ValidationError, "wait for products"):
			self.api.start_order(order, self.stores[0])

	def test_more_than_ordered_and_not_ordered(self):
		order = self.order((self.mug, 3, 4.3333, {}))
		done = self.save((self.mug, 5, 4.3333), (self.soap, 1, 2), order=order, complete=1)
		rows = frappe.get_all("Purchase Receipt Item", {"parent": done["name"]}, ["item_code", "qty", "purchase_order"], order_by="idx")
		self.assertEqual([(r.item_code, r.qty, r.purchase_order) for r in rows], [(self.mug, 3, order), (self.mug, 2, None), (self.soap, 1, None)])
		self.assertEqual((self.stock(self.mug), self.stock(self.soap)), (5, 1))
		self.assertEqual(self.line(done, self.mug)["qty"], 5)

	def test_order_for_two_stores_and_part_of_a_box(self):
		order = self.order((self.mug, 3, 4, {}), (self.mug, 7, 4, {"warehouse": self.warehouses[1]}), (self.card, 1, 24, {"uom": "Receive Box", "conversion_factor": 12}))
		self.assertEqual([line["ordered"] for line in self.api.start_order(order, self.stores[1])["lines"]], [7])
		self.save((self.mug, 7, 4), order=order, store=self.stores[1], complete=1)
		self.assertEqual((self.stock(self.mug), self.stock(self.mug, 1)), (0, 7))
		self.assertEqual([line["ordered"] for line in self.api.start_order(order, self.stores[0])["lines"]], [3, 12])
		with self.assertRaisesRegex(frappe.ValidationError, "Enter a multiple of 12"):
			self.save((self.card, 5, 2), order=order)

	def test_the_orders_taxes_and_currency_are_kept(self):
		account = frappe.db.get_value("Account", {"company": self.company, "account_type": "Tax", "is_group": 0}, "name") or frappe.get_doc({
			"doctype": "Account", "account_name": "Receive GST", "company": self.company, "account_type": "Tax",
			"parent_account": frappe.db.get_value("Account", {"company": self.company, "root_type": "Liability", "is_group": 1, "parent_account": ["is", "set"]}, "name"),
		}).insert(ignore_permissions=True).name  # fmt: skip
		tax = {"charge_type": "On Net Total", "account_head": account, "description": "GST", "rate": 5, "category": "Total", "add_deduct_tax": "Add"}
		own = frappe.get_cached_value("Company", self.company, "default_currency")
		foreign = "USD" if own != "USD" else "CAD"
		order = self.order((self.mug, 2, 10, {}), taxes=[tax], currency=foreign, conversion_rate=1.4)
		done = self.save((self.mug, 2, 10), order=order, complete=1)
		receipt = frappe.get_doc("Purchase Receipt", done["name"])
		self.assertEqual((receipt.currency, receipt.grand_total, done["currency"]), (foreign, 21, foreign))
		self.assertEqual(len(receipt.taxes), 1)
		cost = frappe.db.get_value("Bin", {"item_code": self.mug, "warehouse": self.warehouses[0]}, "valuation_rate")
		self.assertEqual(flt(cost, 2), flt(10 * receipt.conversion_rate, 2))

	def test_sent_twice_is_saved_once(self):
		first = self.save((self.mug, 5, 4), receiving_id="same-id", complete=1)
		again = self.save((self.mug, 5, 4), receiving_id="same-id", complete=1)
		self.assertEqual((first["name"], self.stock(self.mug)), (again["name"], 5))

	def test_same_packing_slip_is_asked_about(self):
		first = self.save((self.mug, 5, 4), note="SLIP-9", complete=1)
		self.assertEqual(self.save((self.mug, 5, 4), note="SLIP-9", complete=1)["same_note"]["name"], first["name"])
		self.assertEqual(self.stock(self.mug), 5)
		self.save((self.mug, 5, 4), note="SLIP-9", complete=1, same_note=1)
		self.assertEqual(self.stock(self.mug), 10)

	def test_changed_by_someone_else(self):
		draft = self.save((self.mug, 5, 4))
		with self.assertRaisesRegex(frappe.ValidationError, "Someone else changed"):
			self.save((self.mug, 6, 4), name=draft["name"], modified="2020-01-01 00:00:00")

	def test_cancel_and_discard(self):
		done = self.save((self.mug, 5, 4), complete=1)
		self.assertEqual(self.api.cancel_delivery(done["name"])["docstatus"], 2)
		self.assertEqual(self.stock(self.mug), 0)
		draft = self.save((self.mug, 5, 4))
		frappe.set_user(ASSOCIATE)
		with self.assertRaises(frappe.PermissionError):
			self.api.discard_delivery(draft["name"])
		own = self.save((self.mug, 5))
		self.api.discard_delivery(own["name"])
		self.assertFalse(frappe.db.exists("Purchase Receipt", own["name"]))

	def test_desk_drafts_are_left_alone(self):
		frappe.set_user("Administrator")
		desk = frappe.get_doc({
			"doctype": "Purchase Receipt", "supplier": self.supplier, "company": self.company, "set_warehouse": self.warehouses[0],
			"items": [{"item_code": self.mug, "qty": 1, "rate": 1, "warehouse": self.warehouses[0]}],
		}).insert()  # fmt: skip
		frappe.set_user(MANAGER)
		self.assertFalse(self.api.get_delivery(desk.name)["editable"])
		self.assertNotIn(desk.name, [r.name for r in self.api.list_deliveries("draft")["rows"]])
		with self.assertRaisesRegex(frappe.ValidationError, "can't be changed"):
			self.save((self.mug, 2, 1), name=desk.name)
		with self.assertRaisesRegex(frappe.ValidationError, "can't be discarded"):
			self.api.discard_delivery(desk.name)

	def test_consigned_products_are_refused(self):
		found = [r.name for r in self.api.search_suppliers("Receive")]
		self.assertIn(self.supplier, found)
		self.assertNotIn(self.consignor, found)
		with self.assertRaisesRegex(frappe.ValidationError, "consignor drop-off"):
			self.save((self.mug, 1, 1), supplier=self.consignor)
		with unittest.mock.patch.object(self.api, "claim", lambda codes: {self.mug: ("app", "Someone")} if self.mug in codes else {}):
			with self.assertRaisesRegex(frappe.ValidationError, "consignor drop-off"):
				self.api.find_products("RCV0001", self.supplier, self.stores[0])
			with self.assertRaisesRegex(frappe.ValidationError, "consignor drop-off"):
				self.save((self.mug, 1, 1))

	def find(self, text, **values):
		return self.api.find_products(text, self.supplier, self.stores[0], **values)

	def test_only_the_suppliers_products_are_found(self):
		self.assertEqual(self.find("MK-77")["rows"][0].item_code, self.mug)
		self.assertFalse(self.api.find_products("MK-77", self.other)["exact"])
		self.assertEqual({r.item_code for r in self.find("receive-")["rows"]}, {self.mug, self.card, self.soap})
		self.assertEqual([r.item_code for r in self.api.find_products("receive-", self.other)["rows"]], [self.lamp])
		self.assertFalse(self.find("receive-lamp-x")["rows"])
		for text in ("RCV0002", self.lamp):
			with self.assertRaisesRegex(frappe.ValidationError, "product of Receive Other, not of Receive Maker"):
				self.find(text)
		with self.assertRaisesRegex(frappe.ValidationError, "product of Receive Other"):
			self.save((self.lamp, 1, 1))
		with self.assertRaisesRegex(frappe.ValidationError, "product of Receive Other"):
			self.api.link_products(self.supplier, [self.lamp])

	def test_product_without_a_supplier(self):
		self.assertEqual([(r.item_code, r.unlinked) for r in self.find("ive-vas")["rows"]], [(self.vase, 1)])
		self.assertEqual(self.find("RCV0003")["rows"][0].unlinked, 1)
		self.assertEqual(self.save((self.vase, 1, 1)), {"unlinked": [{"item_code": self.vase, "item_name": "Receive-Vase"}]})
		self.assertFalse(self.api.list_deliveries("draft")["rows"])
		frappe.set_user(ASSOCIATE)
		self.assertFalse(self.find("ive-vas")["rows"])
		for act in (lambda: self.find("RCV0003"), lambda: self.save((self.vase, 1))):
			with self.assertRaisesRegex(frappe.ValidationError, "Ask a manager"):
				act()
		with self.assertRaises(frappe.PermissionError):
			self.api.link_products(self.supplier, [self.vase])

		frappe.set_user(MANAGER)
		for _again in range(2):
			self.api.link_products(self.supplier, [self.vase])
		self.assertEqual(frappe.get_all("Item Supplier", {"parent": self.vase}, pluck="supplier"), [self.supplier])
		self.save((self.vase, 1, 1), complete=1)
		self.assertEqual(self.stock(self.vase), 1)

	def test_what_the_order_has_is_accepted(self):
		order = self.order((self.vase, 2, 3, {}))
		frappe.set_user(ASSOCIATE)
		self.assertFalse(self.find("RCV0003", order=order)["rows"][0].unlinked)
		self.assertEqual(self.save((self.vase, 2), order=order)["lines"][0]["qty"], 2)

	def test_wrong_quantities(self):
		for qty, message in ((-1, "below zero"), ("abc", "as a number"), (1.5, "whole numbers"), (4006381333931, "too many")):
			with self.assertRaisesRegex(frappe.ValidationError, message):
				self.save((self.mug, qty, 1))
		with self.assertRaisesRegex(frappe.ValidationError, "at least one"):
			self.save((self.mug, 0, 1))

	def test_only_staff(self):
		for user in (CUSTOMER, "Guest"):
			frappe.set_user(user)
			for method in (self.api.get_boot, self.api.list_orders, self.api.list_deliveries, self.api.search_suppliers):
				with self.assertRaises(frappe.PermissionError):
					method()
