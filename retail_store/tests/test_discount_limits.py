"""Offline tests: discount limits per role on the till."""

import importlib
import sys
import types
import unittest
from unittest import mock


class DiscountError(Exception):
	pass


class Row(types.SimpleNamespace):
	def get(self, key, default=None):
		return getattr(self, key, default)


class Doc(Row):
	pass


def line(idx=1, item_code="ITEM-X", price_list_rate=100, rate=100, distributed=0, net_amount=None, qty=1):
	if net_amount is None:
		net_amount = rate * qty - distributed
	return Row(
		idx=idx,
		item_code=item_code,
		price_list_rate=price_list_rate,
		rate=rate,
		qty=qty,
		distributed_discount_amount=distributed,
		net_amount=net_amount,
	)


class DiscountLimitTest(unittest.TestCase):
	def setUp(self):
		self.frappe = frappe = types.ModuleType("frappe")
		frappe._ = lambda text: text
		frappe.throw = mock.Mock(side_effect=lambda msg, *a, **k: (_ for _ in ()).throw(DiscountError(msg)))
		frappe.session = types.SimpleNamespace(user="cashier@example.com")
		frappe.get_roles = mock.Mock(return_value=["Sales Associate"])
		frappe.get_meta = mock.Mock(return_value=types.SimpleNamespace(has_field=lambda f: True))
		self.settings = {"max_discount_employee": 25, "max_discount_manager": 50}
		frappe.db = mock.Mock()
		# As in Frappe: a Percent field that was never saved reads as 0.0 here ...
		frappe.db.get_single_value = lambda dt, f: float(self.settings.get(f) or 0)
		# ... and only the stored row shows that it is missing.
		frappe.db.get_values = lambda dt, filters, *a, **k: (
			((self.settings[filters["field"]],),) if filters["field"] in self.settings else ()
		)
		frappe.db.set_single_value = lambda dt, f, value: self.settings.update({f: value})
		utils = types.ModuleType("frappe.utils")
		utils.flt = lambda v, precision=None: round(float(v or 0), precision if precision is not None else 9)
		utils.cint = lambda v: int(float(v or 0))
		utils.escape_html = lambda s: s
		frappe.utils = utils
		patcher = mock.patch.dict(sys.modules, {"frappe": frappe, "frappe.utils": utils})
		patcher.start()
		self.addCleanup(patcher.stop)
		sys.modules.pop("retail_store.pos.discounts", None)
		self.addCleanup(sys.modules.pop, "retail_store.pos.discounts", None)
		self.discounts = importlib.import_module("retail_store.pos.discounts")

	def as_user(self, user, *roles):
		self.frappe.session.user = user
		self.frappe.get_roles.return_value = list(roles)

	def invoice(self, *items, doctype="Sales Invoice", **values):
		base = dict(doctype=doctype, is_pos=1, is_return=0, items=list(items))
		base.update(values)
		return Doc(**base)

	def check(self, doc):
		self.discounts.validate_invoice(doc, "validate")

	def assertBlocked(self, doc, *texts):
		with self.assertRaises(DiscountError) as caught:
			self.check(doc)
		for text in texts:
			self.assertIn(text, str(caught.exception))

	# Employees: 25%
	def test_employee_at_25_percent_passes(self):
		self.check(self.invoice(line(rate=75)))

	def test_employee_at_26_percent_is_blocked(self):
		self.assertBlocked(
			self.invoice(line(idx=2, item_code="ITEM-X", rate=74)),
			"Max discount for your role is 25%.",
			"Line 2 (ITEM-X) is discounted 26%.",
		)

	def test_employee_rate_typed_in_by_hand(self):
		# A typed rate leaves discount_percentage at 0, but the rate itself is lower.
		self.assertBlocked(self.invoice(line(rate=70)), "discounted 30%")

	def test_user_without_store_role_gets_employee_limit(self):
		self.as_user("someone@example.com", "Sales User")
		self.assertBlocked(self.invoice(line(rate=60)), "Max discount for your role is 25%")
		self.as_user("nobody@example.com")
		self.assertBlocked(self.invoice(line(rate=60)), "Max discount for your role is 25%")

	def test_pos_invoice_is_checked_too(self):
		self.assertBlocked(self.invoice(line(rate=50), doctype="POS Invoice", is_pos=0), "discounted 50%")

	# Store managers: 50%
	def test_manager_at_50_percent_passes(self):
		for role in ("Store Manager", "Sales Store Manager"):
			self.as_user("manager@example.com", "Sales Associate", role)
			self.check(self.invoice(line(rate=50)))

	def test_manager_at_51_percent_is_blocked(self):
		self.as_user("manager@example.com", "Store Manager")
		self.assertBlocked(self.invoice(line(rate=49)), "Max discount for your role is 50%", "discounted 51%")

	# Exempt
	def test_system_manager_is_exempt(self):
		self.as_user("boss@example.com", "System Manager", "Sales Associate")
		self.check(self.invoice(line(rate=0)))

	def test_administrator_is_exempt(self):
		self.as_user("Administrator")
		self.check(self.invoice(line(rate=0)))

	# Stacking
	def test_line_and_invoice_discount_stacked_are_blocked(self):
		# 10% on the line (rate 90), then 20% on the invoice: 18 of 90 spread on the line.
		item = line(rate=90, distributed=18, net_amount=72)
		self.assertBlocked(self.invoice(item, additional_discount_percentage=20, discount_amount=18), "discounted 28%")

	def test_stacked_within_limit_passes(self):
		# 10% on the line, then 10% on the invoice: 19%.
		item = line(rate=90, distributed=9, net_amount=81)
		self.check(self.invoice(item, additional_discount_percentage=10, discount_amount=9))

	def test_invoice_discount_amount_without_distributed_lines(self):
		# Fallback: the invoice discount is worked out from the totals.
		item = line(rate=90, distributed=0, net_amount=90)
		doc = self.invoice(item, discount_amount=18.9, grand_total=75.6, apply_discount_on="Grand Total")  # $90 + 5% GST, 20% off
		self.assertBlocked(doc, "discounted 28%")

	def test_markup_is_not_a_discount(self):
		self.check(self.invoice(line(rate=120)))

	# Skipped documents and lines
	def test_returns_are_skipped(self):
		self.check(self.invoice(line(rate=10), is_return=1))

	def test_backfilled_sales_are_skipped(self):
		self.check(self.invoice(line(rate=10), is_backfilled_sale=1))

	def test_non_pos_sales_invoice_is_not_checked(self):
		self.check(self.invoice(line(rate=10), is_pos=0))

	def test_line_without_price_list_rate_is_skipped(self):
		self.check(self.invoice(line(price_list_rate=0, rate=0)))

	def test_rounding_does_not_block_exactly_25(self):
		self.check(self.invoice(line(rate=74.995)))

	# Settings
	def test_limits_come_from_settings(self):
		self.settings["max_discount_employee"] = 10
		self.assertBlocked(self.invoice(line(rate=85)), "Max discount for your role is 10%")

	def test_limit_never_saved_uses_default(self):
		self.settings.clear()
		self.check(self.invoice(line(rate=75)))
		self.assertBlocked(self.invoice(line(rate=74)), "Max discount for your role is 25%")
		self.as_user("manager@example.com", "Store Manager")
		self.check(self.invoice(line(rate=50)))
		self.assertBlocked(self.invoice(line(rate=49)), "Max discount for your role is 50%")

	def test_empty_setting_uses_default_but_zero_is_kept(self):
		for empty in (None, ""):
			self.settings["max_discount_employee"] = empty
			self.check(self.invoice(line(rate=75)))
		for zero in (0, "0", "0.0"):
			self.settings["max_discount_employee"] = zero
			self.assertBlocked(self.invoice(line(rate=99)), "Max discount for your role is 0%")

	def run_patch(self):
		names = ("allow_till_discounts_by_role", "fill_in_discount_limits")
		for name in names:
			sys.modules.pop(f"retail_store.patches.v0_6.{name}", None)
			self.addCleanup(sys.modules.pop, f"retail_store.patches.v0_6.{name}", None)
		importlib.import_module("retail_store.patches.v0_6.fill_in_discount_limits").execute()

	def test_patch_fills_in_limits_never_saved(self):
		self.settings.clear()
		self.run_patch()
		self.assertEqual(self.settings, {"max_discount_employee": 25, "max_discount_manager": 50})

	def test_patch_keeps_saved_limits_and_zero(self):
		self.settings.update({"max_discount_employee": "0", "max_discount_manager": "40"})
		self.run_patch()
		self.assertEqual(self.settings, {"max_discount_employee": "0", "max_discount_manager": "40"})


if __name__ == "__main__":
	unittest.main()


	def test_employee_coupon_plus_typed_discount_over_25_is_blocked_for_cashier(self):
		# 25% Employee coupon distributed on the line, plus a typed line discount.
		self.as_user("cashier@example.com", "Sales Associate")
		doc = self.invoice(
			line(price_list_rate=100, rate=95, distributed=25, net_amount=70),
			coupon_code="EMPLOYEE",
		)
		self.assertBlocked(doc, "Max discount")

	def test_employee_coupon_alone_at_25_passes_for_cashier(self):
		self.as_user("cashier@example.com", "Sales Associate")
		self.check(self.invoice(line(price_list_rate=100, rate=100, distributed=25, net_amount=75), coupon_code="EMPLOYEE"))

	def test_employee_coupon_plus_typed_discount_within_50_passes_for_manager(self):
		self.as_user("manager@example.com", "Store Manager")
		self.check(self.invoice(line(price_list_rate=100, rate=95, distributed=25, net_amount=70), coupon_code="EMPLOYEE"))

	def test_employee_coupon_plus_typed_discount_over_50_is_blocked_for_manager(self):
		self.as_user("manager@example.com", "Store Manager")
		doc = self.invoice(
			line(price_list_rate=100, rate=80, distributed=40, net_amount=40),
			coupon_code="EMPLOYEE",
		)
		self.assertBlocked(doc, "Max discount")
