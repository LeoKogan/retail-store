"""Offline tests for the webshop QA fixes."""

import importlib
import sys
import types
import unittest
from html import escape
from pathlib import Path
from unittest import mock

APP = Path(__file__).resolve().parents[1]


def _frappe_stub():
	f = types.ModuleType("frappe")
	u = types.ModuleType("frappe.utils")
	u.cint = lambda v: int(v or 0)
	u.flt = lambda v: float(v or 0)
	u.fmt_money = lambda v, currency=None: f"{float(v or 0):.2f}"
	u.nowdate = lambda: "2026-12-31"
	u.escape_html = escape
	f.utils = u
	f._ = lambda s: s
	f.whitelist = lambda *a, **k: (lambda fn: fn)
	f.session = types.SimpleNamespace(user="Guest")
	f.db = mock.Mock()
	f.get_roles = lambda user=None: ["Customer", "All"]
	f.get_all = mock.Mock(return_value=[])
	f.throw = mock.Mock(side_effect=lambda msg, *a, **k: (_ for _ in ()).throw(Exception(msg)))
	f.Redirect = type("Redirect", (Exception,), {})
	f.local = types.SimpleNamespace(request=None, session=f.session, flags=types.SimpleNamespace(), response={})
	return f, u


class WebshopQATest(unittest.TestCase):
	def setUp(self):
		self.f, self.u = _frappe_stub()
		self.patcher = mock.patch.dict(sys.modules, {"frappe": self.f, "frappe.utils": self.u})
		self.patcher.start()
		self.addCleanup(self.patcher.stop)
		for name in list(sys.modules):
			if name.startswith("retail_store.webshop"):
				sys.modules.pop(name, None)
				self.addCleanup(sys.modules.pop, name, None)

	def test_search_js_escapes_dropdown_fields(self):
		js = (APP / "public" / "js" / "shop_search.js").read_text()
		self.assertIn("escape_html", js)
		self.assertIn("createTextNode", js)
		self.assertIn("No products found", js)
		self.assertNotIn("${key}", js)
		self.assertNotIn("${res.web_item_name}", js)

	def test_shopper_sidebar_keeps_orders_only(self):
		portal = importlib.import_module("retail_store.webshop.portal")
		self.f.db.get_value.return_value = "Website User"
		items = [
			{"route": "/orders", "title": "Orders"},
			{"route": "/invoices", "title": "Invoices"},
			{"route": "/shipments", "title": "Shipments"},
			{"route": "/addresses", "title": "Addresses"},
			{"route": "/me", "title": "My Account"},
		]
		kept = [i["route"] for i in portal.filter_sidebar(items, "shopper@example.com")]
		self.assertEqual(kept, ["/orders", "/me"])

	def test_website_user_desk_paths_redirect(self):
		portal = importlib.import_module("retail_store.webshop.portal")
		self.f.session.user = "shopper@example.com"
		self.f.db.get_value.return_value = "Website User"
		self.f.db.exists.return_value = True
		self.f.local.request = types.SimpleNamespace(path="/desk", method="GET")
		self.f.local.session = self.f.session
		shop = types.ModuleType("retail_store.shop_front")
		shop.is_enabled = lambda: True
		with mock.patch.dict(sys.modules, {"retail_store.shop_front": shop}):
			with self.assertRaises(self.f.Redirect):
				portal.set_guest_home()
		self.assertEqual(self.f.local.flags.redirect_location, "/shop")

	def test_permission_lookup_uses_portal_user_and_contact(self):
		perm = importlib.import_module("retail_store.webshop.permissions")

		def get_all(dt, filters=None, pluck=None, **kwargs):
			if dt == "Portal User":
				return ["CUST-1"]
			if dt == "Contact":
				return ["CONT-1"]
			if dt == "Contact Email":
				return []
			if dt == "Dynamic Link":
				return ["CUST-1"]
			return []

		self.f.get_all.side_effect = get_all
		self.assertEqual(perm.customers_for_user("shopper@example.com"), ["CUST-1"])
		own = types.SimpleNamespace(doctype="Sales Order", get=lambda k, d=None: {"customer": "CUST-1", "contact_email": ""}.get(k, d))
		own.doctype = "Sales Order"
		other = types.SimpleNamespace(doctype="Sales Order", get=lambda k, d=None: {"customer": "CUST-2", "contact_email": ""}.get(k, d))
		other.doctype = "Sales Order"
		self.f.db.get_value.return_value = "Website User"
		self.assertTrue(perm.has_website_permission(own, user="shopper@example.com"))
		self.assertFalse(perm.has_website_permission(other, user="shopper@example.com"))

	def test_zero_quantity_is_rejected(self):
		cart = importlib.import_module("retail_store.webshop.cart")
		with self.assertRaises(Exception) as raised:
			cart.update_cart("YC-CR-SDC", 0)
		self.assertIn("quantity", str(raised.exception).lower())

	def test_banner_follows_shipping_flags(self):
		checkout = importlib.import_module("retail_store.webshop.checkout")
		brand = types.ModuleType("retail_store.site_branding")
		brand.setting = lambda field: {
			"web_pickup_label": "Pick up at the Calgary Farmers' Market (West or South)",
			"local_delivery_label": "Calgary delivery (free on orders $50+)",
			"local_delivery_free_minimum": 50,
			"national_shipping_label": "Canada-wide shipping (free on orders $150+)",
			"national_shipping_free_minimum": 150,
		}.get(field, "")
		flags = {"enable_local_delivery": 0, "enable_national_shipping": 0}
		self.f.db.get_single_value.side_effect = lambda dt, field: flags.get(field)
		with mock.patch.dict(sys.modules, {"retail_store.site_branding": brand}):
			text = checkout.fulfillment_banner()
		self.assertIn("Pick up", text)
		self.assertNotIn("delivery", text.lower())
		self.assertNotIn("shipping", text.lower())
		flags["enable_local_delivery"] = 1
		flags["enable_national_shipping"] = 1
		with mock.patch.dict(sys.modules, {"retail_store.site_branding": brand}):
			text = checkout.fulfillment_banner()
		self.assertIn("Calgary", text)
		self.assertIn("Canada-wide", text)

	def test_setup_all_still_accepts_cutover_arguments(self):
		setup = importlib.import_module("retail_store.webshop.setup")
		self.assertTrue(callable(setup.setup_all))
		self.assertTrue(callable(setup.setup_variants))
		self.assertTrue(callable(setup.ensure_portal_permissions))
		args = setup.setup_all.__code__.co_varnames[: setup.setup_all.__code__.co_argcount]
		self.assertEqual(args, ("company", "preserve_credentials", "include_test_item"))

	def test_test_item_public_copy_hides_the_removal_hint(self):
		setup = importlib.import_module("retail_store.webshop.setup")
		self.assertNotIn("remove_test_item", setup.TEST_ITEM_PUBLIC_DESCRIPTION)
		self.assertIn("remove_test_item", setup.TEST_ITEM_INTERNAL_NOTE)
		self.assertTrue(setup.TEST_ITEM_IMAGE.endswith("shop_placeholder.svg"))

	def test_product_health_hides_inline_filters(self):
		js = (APP / "retail_store" / "report" / "product_health" / "product_health.js").read_text()
		self.assertIn("inlineFilters: false", js)

	def test_cart_price_does_not_wrap(self):
		css = (APP / "public" / "css" / "shop_front.css").read_text()
		self.assertIn("white-space: nowrap", css)
		html = (APP / "www" / "shop_cart.html").read_text()
		self.assertIn("rs-cart-price", html)
		self.assertIn("Sign in to check out", html)

	def test_thanks_page_without_order_is_friendly(self):
		html = (APP / "www" / "checkout_thanks.html").read_text()
		py = (APP / "www" / "checkout_thanks.py").read_text()
		self.assertIn("missing_order", html)
		self.assertIn("missing_order", py)
		self.assertNotIn("DoesNotExistError", py)

	def test_listing_drops_the_empty_filter_column(self):
		js = (APP / "public" / "js" / "shop_listing.js").read_text()
		css = (APP / "public" / "css" / "shop_front.css").read_text()
		self.assertIn("rs-listing-full", js)
		self.assertIn("webshopFiltersPresent", js)
		self.assertIn("col-md-12", js)
		self.assertIn("rs-listing-full", css)
		self.assertIn("max-width: none", css)

	def test_variant_patch_is_registered(self):
		self.assertIn("retail_store.patches.v0_8.setup_webshop_variants", (APP / "patches.txt").read_text())

	def _variant_store(self, website_items, prices, variants, fail_on=None):
		"""Minimal Website Item store for setup_variants."""
		store = {row["name"]: dict(row) for row in website_items}
		inserted = []

		def get_value(doctype, filters=None, field=None, **kwargs):
			if doctype == "Webshop Settings":
				return {"price_list": "Standard Selling", "enable_variants": 1, "hide_variants": 1}.get(filters if isinstance(filters, str) else field)
			if doctype == "Item Price":
				code = filters.get("item_code") if isinstance(filters, dict) else None
				return prices.get(code)
			if doctype == "Item":
				name = filters if isinstance(filters, str) else (filters or {}).get("name")
				if field == "item_code":
					return name
				return None
			if doctype == "Website Item":
				if isinstance(filters, dict) and filters.get("item_code"):
					for row in store.values():
						if row.get("item_code") == filters["item_code"]:
							return row["name"] if field == "name" else row.get(field)
					return None
				if isinstance(filters, str) and filters in store:
					return store[filters].get(field) if field != "name" else filters
			return None

		def exists(doctype, name=None):
			if doctype == "DocType":
				return name in ("Website Item", "Webshop Settings")
			if doctype == "Website Item":
				return name in store
			if doctype == "Item":
				return True
			return False

		def get_all(doctype, filters=None, fields=None, pluck=None, **kwargs):
			if doctype == "Item" and filters and filters.get("has_variants"):
				return [types.SimpleNamespace(name="TMPL", item_name="Template")]
			if doctype == "Item" and filters and filters.get("variant_of"):
				return list(variants)
			if doctype == "Website Item":
				return [types.SimpleNamespace(**row) for row in store.values()]
			return []

		def set_value(doctype, name, values, value=None):
			if doctype == "Website Item" and name in store:
				if isinstance(values, dict):
					store[name].update(values)
				else:
					store[name][values] = value

		def get_doc(doc):
			if isinstance(doc, str):
				return types.SimpleNamespace(item_code=doc, item_name=doc, item_group="G", variant_of="TMPL", name=doc)
			raise AssertionError("insert path should not build a new Website Item when one exists")

		self.f.db.get_value.side_effect = get_value
		self.f.db.exists.side_effect = exists
		self.f.db.set_value.side_effect = set_value
		self.f.db.get_single_value.side_effect = lambda dt, field: "Standard Selling" if field == "price_list" else 1
		self.f.get_all.side_effect = get_all
		self.f.get_doc = mock.Mock(side_effect=get_doc)
		self.f.get_single = lambda dt: types.SimpleNamespace(
			enable_variants=1, hide_variants=1, flags=types.SimpleNamespace(), save=lambda **k: None
		)
		self.f.log_error = mock.Mock()
		self.inserted = inserted
		self.store = store
		self.fail_on = fail_on

	def test_existing_unpublished_website_item_is_published_not_inserted(self):
		self._variant_store(
			[{"name": "WEB-ODD-ROUTE", "item_code": "DS-GB-02", "published": 0, "route": "old/path"}],
			{"DS-GB-02": 12},
			["DS-GB-02"],
		)
		setup = importlib.import_module("retail_store.webshop.setup")
		result = setup.setup_variants()
		self.assertEqual(self.store["WEB-ODD-ROUTE"]["published"], 1)
		self.assertEqual(result["published_variants"], 1)
		self.assertEqual(result["skipped"], 0)

	def test_mixed_variant_set_skips_a_bad_item_and_continues(self):
		self._variant_store(
			[
				{"name": "WI-OLD", "item_code": "ds-gb-02", "published": 0, "route": "x"},
				{"name": "WI-OK", "item_code": "OK-1", "published": 1, "route": "products/ok"},
			],
			{"DS-GB-02": 12, "OK-1": 9, "BAD-1": 5},
			["DS-GB-02", "OK-1", "BAD-1"],
		)
		setup = importlib.import_module("retail_store.webshop.setup")

		original = setup._ensure_variant_website_item

		def wrapped(item_code):
			if item_code == "BAD-1":
				raise RuntimeError("boom")
			return original(item_code)

		setup._ensure_variant_website_item = wrapped
		result = setup.setup_variants()
		self.assertEqual(self.store["WI-OLD"]["published"], 1)
		self.assertEqual(self.store["WI-OK"]["published"], 1)
		self.assertEqual(result["skipped"], 1)
		self.assertGreaterEqual(result["published_variants"], 1)
		self.f.log_error.assert_called()

	def _search_index_enqueue(self, method, *args, **kwargs):
		self.enqueued.append((method, kwargs))

	def test_setup_variants_enqueues_at_most_one_search_reindex(self):
		items = []
		prices = {}
		variants = []
		for i in range(40):
			code = f"VAR-{i:02d}"
			items.append({"name": f"WI-{code}", "item_code": code, "published": 0, "route": f"products/{code}"})
			prices[code] = 10
			variants.append(code)
		self._variant_store(items, prices, variants)
		self.enqueued = []
		self.f.enqueue = self._search_index_enqueue
		self.f.flags = self.f.local.flags
		setup = importlib.import_module("retail_store.webshop.setup")

		original_set = self.f.db.set_value.side_effect

		def set_value_and_index(doctype, name, values, value=None):
			original_set(doctype, name, values, value)
			if doctype == "Website Item":
				# A document save would enqueue one search-index job per Website Item.
				self.f.enqueue("frappe.search.website_search.update_index_for_path", path=name)

		self.f.db.set_value.side_effect = set_value_and_index
		result = setup.setup_variants()
		self.assertEqual(result["published_variants"], 40)
		self.assertLessEqual(len(self.enqueued), 1)
		self.assertEqual(len(self.enqueued), 1)
		method, kwargs = self.enqueued[0]
		self.assertIn("build_index_for_all_routes", str(method))
		self.assertEqual(kwargs.get("job_id"), setup.SEARCH_INDEX_REINDEX_JOB_ID)
		self.assertTrue(kwargs.get("deduplicate"))

		self.enqueued.clear()
		second = setup.setup_variants()
		self.assertEqual(second["published_variants"], 0)
		self.assertEqual(self.enqueued, [])

	def test_setup_variants_survives_queue_overloaded_on_reindex(self):
		self._variant_store(
			[{"name": "WI-1", "item_code": "VAR-1", "published": 0, "route": "products/var-1"}],
			{"VAR-1": 8},
			["VAR-1"],
		)
		self.f.flags = self.f.local.flags
		self.f.QueueOverloaded = type("QueueOverloaded", (Exception,), {})

		def boom(*args, **kwargs):
			raise self.f.QueueOverloaded("Too many queued background jobs (600)")

		self.f.enqueue = boom
		setup = importlib.import_module("retail_store.webshop.setup")
		result = setup.setup_variants()
		self.assertEqual(result["published_variants"], 1)
		self.f.log_error.assert_called()

	def test_setup_all_signature_stays_backward_compatible(self):
		setup = importlib.import_module("retail_store.webshop.setup")
		args = setup.setup_all.__code__.co_varnames[: setup.setup_all.__code__.co_argcount]
		self.assertEqual(args, ("company", "preserve_credentials", "include_test_item"))
		self.assertTrue(callable(setup.suppress_per_item_website_search_index))


if __name__ == "__main__":
	unittest.main()
