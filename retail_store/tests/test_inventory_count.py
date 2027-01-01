"""Inventory counts on a site: who may do what, scans, the review and the stock afterwards."""

import types
import unittest
import unittest.mock

try:
	import frappe
	from frappe.tests import IntegrationTestCase
except ImportError as error:
	raise unittest.SkipTest("needs a bench") from error

from frappe.utils import add_days, flt, now_datetime

ASSOCIATE, MANAGER, ADMIN = "count-associate@example.com", "count-manager@example.com", "count-admin@example.com"


class TestInventoryCount(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		from retail_store import inventory_count

		cls.api = inventory_count
		cls.company = frappe.db.get_default("company") or frappe.get_all("Company", pluck="name")[0]
		frappe.db.set_single_value("Retail Store Settings", "outlet_warehouse_group", None)
		cls.warehouse = frappe.get_doc({
			"doctype": "Warehouse", "warehouse_name": "Count Test", "company": cls.company,
		}).insert().name  # fmt: skip
		cls.store = frappe.get_doc({
			"doctype": "Store Outlets", "outlet_name": "Count Test", "warehouse": cls.warehouse,
		}).insert(ignore_mandatory=True).name  # fmt: skip
		for user, role in ((ASSOCIATE, "Sales Associate"), (MANAGER, "Store Manager"), (ADMIN, "System Manager")):
			if not frappe.db.exists("User", user):
				doc = frappe.get_doc({"doctype": "User", "email": user, "first_name": role, "send_welcome_email": 0})
				doc.append("roles", {"role": role})
				doc.insert(ignore_permissions=True)
		for brand in ("Count Red", "Count Blue"):
			if not frappe.db.exists("Brand", brand):
				frappe.get_doc({"doctype": "Brand", "brand": brand}).insert()
		cls.items = {}
		for code, qty, brand in (("A", 5, "Count Red"), ("B", 3, "Count Blue"), ("C", 0, "Count Red"), ("NEW", None, None)):
			cls.items[code] = cls.make_item(f"COUNT-{code}", brand=brand)
			if qty is not None:
				cls.receive(cls.items[code], qty or 1)
		cls.issue(cls.items["C"], 1)

	@classmethod
	def make_item(cls, code, **values):
		return frappe.get_doc({
			"doctype": "Item", "item_code": code, "item_name": code, "stock_uom": "Nos", "is_stock_item": 1,
			"item_group": frappe.db.get_value("Item Group", {"is_group": 0}, "name"), **values,
		}).insert().name  # fmt: skip

	@classmethod
	def move(cls, purpose, field, item, qty):
		entry = frappe.get_doc({
			"doctype": "Stock Entry", "stock_entry_type": purpose, "company": cls.company,
			"items": [{"item_code": item, "qty": qty, field: cls.warehouse, "basic_rate": 10}],
		}).insert()  # fmt: skip
		entry.submit()

	@classmethod
	def receive(cls, item, qty):
		cls.move("Material Receipt", "t_warehouse", item, qty)

	@classmethod
	def issue(cls, item, qty):
		cls.move("Material Issue", "s_warehouse", item, qty)

	def setUp(self):
		# The counting code commits each batch. The test's own data has to go again afterwards.
		for name in ("commit", "rollback"):
			patcher = unittest.mock.patch.object(frappe.db, name, self._keep(getattr(frappe.db, name)))
			patcher.start()
			self.addCleanup(patcher.stop)
		frappe.db.savepoint("count_test")
		self.addCleanup(self.undo)
		self.let_consigned_products_be_counted()
		self.scans = 0
		frappe.set_user(MANAGER)

	def _keep(self, original):
		def run(*args, **kwargs):
			if kwargs.get("save_point"):
				return original(*args, **kwargs)

		return run

	def let_consigned_products_be_counted(self):
		"""A full count now holds consigned products that never moved in this warehouse.

		The consignor app refuses to complete a count with consigned products while its stock
		posting is off, or in a warehouse that is not one of its stores. These tests are about
		the count itself, so they turn that posting on and make this warehouse a consignor store.
		The savepoint puts the settings back.
		"""
		if not frappe.db.exists("DocType", "Consignor Settings"):
			return
		frappe.db.set_single_value("Consignor Settings", "enable_stock_posting", 1)
		# The stores are the warehouses under the outlet group, or under Retail.
		group = frappe.db.get_single_value("Consignor Settings", "outlet_warehouse_group") or frappe.db.get_value(
			"Warehouse", {"warehouse_name": "Retail", "company": self.company, "is_group": 1}, "name"
		)
		if group:
			# The consignor app finds the warehouses of a group by their tree positions.
			bounds = frappe.db.get_value("Warehouse", group, ["lft", "rgt"], as_dict=True)
			frappe.db.set_value(
				"Warehouse", self.warehouse,
				{"parent_warehouse": group, "lft": bounds.lft + 1, "rgt": bounds.lft + 2},
			)
		frappe.clear_cache()

	def undo(self):
		frappe.set_user("Administrator")
		frappe.db.rollback(save_point="count_test")
		frappe.clear_cache()

	def start(self, count_type="Full", **values):
		return self.api.create_count(self.store, count_type, start=1, **values)

	def scan(self, count, text, qty=1, **values):
		self.scans += 1
		return self.api.add_count(count, values.pop("scan_id", f"{id(self)}-{self.scans}"), text=text, qty=qty, **values)

	def line(self, count, item):
		return frappe.db.get_value(self.api.LINE, {"inventory_count": count, "item_code": item}, "*", as_dict=True)

	def stock(self, item):
		return flt(frappe.db.get_value("Bin", {"item_code": item, "warehouse": self.warehouse}, "actual_qty"))

	def complete(self, count):
		self.api.complete_count(count, to_zero=self.api.get_review(count)["to_zero"])
		return self.api.get_doc(count)

	# Starting

	def codes(self, count):
		return set(frappe.get_all(self.api.LINE, filters={"inventory_count": count}, pluck="item_code", limit_page_length=0))

	def expected_full(self, include_inactive=False):
		"""Enabled stock items that are not templates, plus disabled ones this warehouse has a stock record of."""
		items = frappe.get_all(
			"Item",
			filters={"is_stock_item": 1, "has_variants": 0, "has_batch_no": 0, "has_serial_no": 0},
			fields=["name", "disabled"],
			limit_page_length=0,
		)
		bins = set(frappe.get_all("Bin", filters={"warehouse": self.warehouse}, pluck="item_code", limit_page_length=0))
		return {i.name for i in items if include_inactive or not i.disabled or i.name in bins}

	def test_full_count_loads_every_stock_product(self):
		count = self.start()
		self.assertEqual(self.codes(count), self.expected_full())
		rows = {r.item_code: r for r in self.api.list_lines(count, search="COUNT-")["rows"]}
		self.assertTrue({"COUNT-A", "COUNT-B", "COUNT-C", "COUNT-NEW"} <= set(rows))  # C has no stock left, NEW never had any
		self.assertEqual((rows["COUNT-A"].expected_qty, rows["COUNT-A"].counted_qty), (5, None))
		self.assertEqual(rows["COUNT-NEW"].expected_qty, 0)  # no stock record: expected 0

	def test_full_count_keeps_disabled_products_that_have_a_stock_record(self):
		frappe.db.set_value("Item", "COUNT-B", "disabled", 1)  # has stock here
		frappe.db.set_value("Item", "COUNT-C", "disabled", 1)  # stock record at 0
		frappe.set_user("Administrator")
		gone = self.make_item("COUNT-GONE")  # disabled, and never in this warehouse
		frappe.set_user(MANAGER)
		frappe.db.set_value("Item", gone, "disabled", 1)
		count = self.start()
		codes = self.codes(count)
		self.assertEqual(codes, self.expected_full())
		self.assertTrue({"COUNT-B", "COUNT-C"} <= codes)
		self.assertNotIn(gone, codes)
		self.assertEqual(self.api.preview_count(self.store)["products"], len(codes))

		with_inactive = self.start(include_inactive=1)
		self.assertEqual(self.codes(with_inactive), self.expected_full(include_inactive=True))
		self.assertIn(gone, self.codes(with_inactive))
		self.assertEqual(self.api.preview_count(self.store, include_inactive=1)["products"], len(self.codes(with_inactive)))

	def test_hiding_inactive_products_only_changes_the_list(self):
		frappe.db.set_value("Item", "COUNT-B", "disabled", 1)
		count = self.start()
		shown = {r.item_code for r in self.api.list_lines(count, search="COUNT-", show_inactive=0)["rows"]}
		self.assertIn("COUNT-A", shown)
		self.assertNotIn("COUNT-B", shown)
		self.assertIn("COUNT-B", {r.item_code for r in self.api.list_lines(count, search="COUNT-")["rows"]})
		totals = self.api.get_count(count)
		self.assertEqual((totals["products"], totals["inactive"], totals["inactive_counted"]), (len(self.codes(count)), 1, 0))
		# Hidden or not, the review counts it, and says it is one of the products that go to 0.
		self.scan(count, "COUNT-A", 5)
		review = self.api.get_review(count)
		self.assertEqual(review["totals"]["all"], totals["products"])
		self.assertIn("COUNT-B", self.codes(count))
		self.assertGreaterEqual(review["inactive_to_zero"], 1)
		self.assertEqual(self.complete(count).status, "Completed")
		self.assertEqual(self.stock("COUNT-B"), 0)

	def test_partial_count_by_brand_and_product(self):
		plan = {"brands": ["Count Blue"], "items": ["COUNT-NEW"]}
		self.assertEqual(self.api.preview_count(self.store, "Partial", selection=plan)["products"], 2)
		count = self.start("Partial", selection=plan)
		self.assertEqual({r.item_code for r in self.api.list_lines(count)["rows"]}, {"COUNT-B", "COUNT-NEW"})
		self.assertEqual(self.scan(count, "COUNT-A"), {"not_included": {"item_code": "COUNT-A", "item_name": "COUNT-A"}})
		self.assertEqual(self.scan(count, "COUNT-A", add_product=1)["line"].counted_qty, 1)
		with self.assertRaises(frappe.ValidationError):
			self.start("Partial", selection={})

	def test_inactive_products_only_when_asked(self):
		frappe.db.set_value("Item", "COUNT-B", "disabled", 1)
		# COUNT-B is disabled but still has a stock record here, so a full count keeps it.
		self.assertIn("COUNT-B", self.codes(self.start()))
		count = self.start(include_inactive=1)
		self.scan(count, "COUNT-A", 5)
		self.scan(count, "COUNT-B", 1)
		self.assertEqual(self.complete(count).status, "Completed")
		self.assertEqual((self.stock("COUNT-B"), frappe.db.get_value("Item", "COUNT-B", "disabled")), (1, 1))

	def test_planned_count_is_upcoming_until_staff_start_it(self):
		count = self.api.create_count(self.store, start_at=str(add_days(now_datetime(), 2)), title="Later")
		names = lambda tab: [r.name for r in self.api.list_counts(tab, store=self.store)["rows"]]
		self.assertEqual((names("upcoming"), names("due")), ([count], []))
		frappe.set_user(ASSOCIATE)
		self.api.start_count(count)
		self.assertEqual((names("upcoming"), names("due")), ([], [count]))

	# Counting

	def test_scans_add_up_and_a_repeated_request_counts_once(self):
		count = self.start()
		frappe.set_user(ASSOCIATE)
		self.scan(count, "COUNT-A", 2)
		self.scan(count, "count-a")
		self.scan(count, "COUNT-A", scan_id="same")
		self.scan(count, "COUNT-A", scan_id="same")
		self.assertEqual(self.line(count, "COUNT-A").counted_qty, 4)
		self.assertEqual([e.qty for e in self.api.my_entries(count)], [1, 1, 2])

	def test_barcode_of_a_box_counts_its_pieces(self):
		item = frappe.get_doc("Item", "COUNT-A")
		if not frappe.db.exists("UOM", "Box"):
			frappe.get_doc({"doctype": "UOM", "uom_name": "Box"}).insert(ignore_permissions=True)
		item.append("uoms", {"uom": "Box", "conversion_factor": 12})
		item.append("barcodes", {"barcode": "COUNTBOX", "uom": "Box"})
		item.save(ignore_permissions=True)
		self.assertEqual(self.scan(self.start(), "COUNTBOX", 2)["line"].counted_qty, 24)

	def test_name_gives_choices_and_counts_nothing(self):
		count = self.start()
		self.assertGreater(len(self.scan(count, "COUNT-")["choices"]), 1)
		self.assertEqual(self.api.get_count(count)["counted"], 0)

	def test_correct_remove_and_count_again(self):
		count = self.start()
		first = self.scan(count, "COUNT-A", 2)["entry"]["name"]
		self.scan(count, "COUNT-A", 1)
		self.api.remove_entry(count, first)
		self.assertEqual(self.line(count, "COUNT-A").counted_qty, 1)
		self.assertEqual(self.api.set_counted(count, "COUNT-A", 7, "typed")["line"].counted_qty, 7)
		self.assertEqual(self.api.set_counted(count, "COUNT-B", 0, "zero")["line"].counted, 1)
		self.api.count_again(count, "COUNT-A")
		self.assertEqual((self.line(count, "COUNT-A").counted, self.api.my_entries(count)[0].item_code), (0, "COUNT-B"))

	def test_only_managers_remove_a_scan_of_somebody_else(self):
		count = self.start()
		entry = self.scan(count, "COUNT-A")["entry"]["name"]
		frappe.set_user(ASSOCIATE)
		with self.assertRaises(frappe.PermissionError):
			self.api.remove_entry(count, entry)

	def test_bad_quantities(self):
		count = self.start()
		for qty in ("", "abc", "nan", -1, 1.5, 7700000001):
			with self.assertRaises(frappe.ValidationError, msg=qty):
				self.scan(count, "COUNT-A", qty)

	def test_expected_can_be_hidden_from_staff(self):
		count = self.start(hide_expected=1)
		frappe.set_user(ASSOCIATE)
		answer = self.scan(count, "COUNT-A")
		self.assertNotIn("expected_qty", answer["line"])
		self.assertNotIn("difference", self.api.list_lines(count)["rows"][0])

	def test_product_is_in_one_open_count_at_a_time(self):
		self.scan(self.start(), "COUNT-A")
		with self.assertRaisesRegex(frappe.ValidationError, "another open count"):
			self.scan(self.start(), "COUNT-A")

	# Review and completing

	def test_review_lists(self):
		count = self.start()
		self.scan(count, "COUNT-A", 4)
		review = self.api.get_review(count)
		# Products with no stock record are in the count too, uncounted and expected 0, so they add to
		# "all" and "uncounted" but change no difference.
		extra = len(self.codes(count)) - 3
		self.assertEqual(review["totals"], {"uncounted": 2 + extra, "unmatched": 2, "matched": 0, "excluded": 0, "all": 3 + extra})
		self.assertEqual((review["units"], review["cost"], review["to_zero"]), (-4, -40, 1))
		self.api.exclude(count, tab="uncounted")
		review = self.api.get_review(count, "excluded")
		self.assertEqual((review["totals"]["excluded"], review["to_zero"]), (2 + extra, 0))

	def test_complete_corrects_counted_and_zeroes_uncounted(self):
		count = self.start()
		self.scan(count, "COUNT-A", 7)
		doc = self.complete(count)
		self.assertEqual((doc.status, self.stock("COUNT-A"), self.stock("COUNT-B")), ("Completed", 7, 0))
		line = self.line(count, "COUNT-B")
		self.assertEqual((line.counted, line.expected_qty, line.voucher_type), (0, 3, "Stock Reconciliation"))
		self.assertEqual(self.api.get_review(count)["totals"]["unmatched"], 2)  # the record stays

	def test_excluded_products_keep_their_stock(self):
		count = self.start()
		self.scan(count, "COUNT-A", 1)
		self.api.exclude(count, item_code="COUNT-B")
		self.complete(count)
		self.assertEqual((self.stock("COUNT-A"), self.stock("COUNT-B")), (1, 3))

	def test_sales_after_counting_are_kept(self):
		count = self.start()
		self.scan(count, "COUNT-A", 4)  # one is missing
		self.scan(count, "COUNT-B", 3)
		frappe.set_user("Administrator")
		self.issue("COUNT-A", 2)
		frappe.set_user(MANAGER)
		self.complete(count)
		self.assertEqual((self.stock("COUNT-A"), self.stock("COUNT-B")), (2, 3))

	def test_warns_when_stock_moves_between_two_scans(self):
		count = self.start()
		self.scan(count, "COUNT-A", 2)
		frappe.set_user("Administrator")
		self.issue("COUNT-A", 1)
		frappe.set_user(MANAGER)
		self.scan(count, "COUNT-A", 1)
		self.assertEqual(self.api.get_review(count)["moved"], 1)
		self.api.set_counted(count, "COUNT-A", 4, "again")
		self.assertEqual(self.api.get_review(count)["moved"], 0)

	def test_negative_stock_becomes_what_was_counted(self):
		frappe.set_user("Administrator")
		frappe.db.set_value("Item", "COUNT-C", "allow_negative_stock", 1)
		self.issue("COUNT-C", 2)
		frappe.set_user(MANAGER)
		count = self.start()
		self.scan(count, "COUNT-A", 5)
		rows = {r.item_code: r.difference for r in self.api.get_review(count, "all", search="COUNT-")["rows"]}
		self.assertEqual(rows["COUNT-C"], 2)
		self.complete(count)
		self.assertEqual(self.stock("COUNT-C"), 0)

	def test_new_product_without_a_cost(self):
		count = self.start("Partial", selection={"items": ["COUNT-NEW"]})
		self.scan(count, "COUNT-NEW", 2)
		self.assertEqual((self.complete(count).status, self.stock("COUNT-NEW")), ("Completed", 2))

	def test_more_would_go_to_zero_than_was_agreed(self):
		count = self.start()
		self.scan(count, "COUNT-A", 5)
		with self.assertRaisesRegex(frappe.ValidationError, "nobody counted"):
			self.api.complete_count(count, to_zero=0)
		self.assertEqual(self.stock("COUNT-B"), 3)

	def test_stock_corrected_elsewhere_after_counting(self):
		count = self.start()
		self.scan(count, "COUNT-A", 4)
		self.scan(count, "COUNT-B", 3)
		frappe.db.set_value(self.api.LINE, {"inventory_count": count, "counted": 1}, "counted_at", add_days(now_datetime(), -1))
		frappe.set_user("Administrator")
		frappe.get_doc({
			"doctype": "Stock Reconciliation", "purpose": "Stock Reconciliation", "company": self.company,
			"items": [{"item_code": "COUNT-A", "warehouse": self.warehouse, "qty": 4}],
		}).insert().submit()  # fmt: skip
		frappe.set_user(MANAGER)
		doc = self.complete(count)
		self.assertEqual((doc.status, self.stock("COUNT-A")), ("Counting", 4))
		self.assertIn("COUNT-A", doc.error)

	# Products of other apps

	def other_app(self, reason=None, post=None):
		module = types.SimpleNamespace(
			__name__="other_app",
			claim=lambda codes: {code: "ann" for code in codes if code in ("COUNT-B", "COUNT-C")},
			get_blocked=lambda warehouse: reason,
			post=unittest.mock.Mock(side_effect=post or (lambda doc, lines: {"COUNT-B": {"note": "Look at this"}})),
		)
		patcher = unittest.mock.patch.object(self.api, "get_handlers", lambda: [module])
		patcher.start()
		self.addCleanup(patcher.stop)
		return module

	def test_other_app_gets_its_lines_and_the_store_leaves_them(self):
		module = self.other_app()
		count = self.start()
		self.scan(count, "COUNT-A", 4)
		self.scan(count, "COUNT-B", 1)
		self.assertEqual(self.complete(count).status, "Completed")
		lines = {line.item_code: line for line in module.post.call_args.args[1]}
		self.assertEqual(sorted(lines), ["COUNT-B", "COUNT-C"])
		b = lines["COUNT-B"]
		self.assertEqual((b.owner_name, b.counted_qty, b.expected_qty, b.available_qty, b.new_qty), ("ann", 1, 3, 3, 1))
		self.assertEqual((self.stock("COUNT-A"), self.stock("COUNT-B")), (4, 3))
		self.assertEqual((self.line(count, "COUNT-B").posted, self.line(count, "COUNT-B").error), (1, "Look at this"))

	def test_other_app_refuses_and_the_count_opens_again(self):
		def refuse(doc, lines):
			frappe.throw("Not this one")

		self.other_app(post=refuse)
		count = self.start()
		self.scan(count, "COUNT-B", 1)
		doc = self.complete(count)
		self.assertEqual((doc.status, doc.error), ("Counting", "Not this one"))

	def test_blocked_products_are_excluded_first(self):
		module = self.other_app(reason="Set it up first.")
		count = self.start()
		self.scan(count, "COUNT-A", 5)
		blocked = self.api.get_review(count)["blocked"]
		self.assertEqual([(row["reason"], row["products"]) for row in blocked], [("Set it up first.", 2)])
		with self.assertRaisesRegex(frappe.ValidationError, "Set it up first"):
			self.complete(count)
		self.api.exclude(count, handler="other_app")
		self.assertEqual(self.complete(count).status, "Completed")
		module.post.assert_not_called()
		self.assertEqual(self.stock("COUNT-B"), 3)

	# Access

	def test_only_the_store_manager_completes(self):
		count = self.start()
		self.scan(count, "COUNT-A")
		for user in (ASSOCIATE, ADMIN):
			frappe.set_user(user)
			for call in (
				lambda: self.api.complete_count(count, 99),
				lambda: self.api.exclude(count, item_code="COUNT-A"),
				lambda: self.api.cancel_count(count),
			):
				with self.assertRaises(frappe.PermissionError):
					call()
		frappe.set_user(ASSOCIATE)
		for call in (lambda: self.api.create_count(self.store), lambda: self.api.get_review(count)):
			with self.assertRaises(frappe.PermissionError):
				call()
		frappe.set_user("Guest")
		with self.assertRaises(frappe.PermissionError):
			self.api.get_boot()

	def test_discard_changes_nothing(self):
		count = self.start()
		self.scan(count, "COUNT-A")
		self.api.cancel_count(count)
		self.assertEqual(self.stock("COUNT-A"), 5)
		with self.assertRaises(frappe.ValidationError):
			self.scan(count, "COUNT-A")
