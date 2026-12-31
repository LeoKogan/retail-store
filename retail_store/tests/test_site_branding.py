"""Configurable retail branding, receipt rendering and migration."""

import hashlib
import importlib
import json
import re
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

from jinja2 import Environment

APP = Path(__file__).resolve().parents[1]
# SHA-256 of the receipt rendered with the previous, fixed branding.
OLD_RECEIPT = '83907ca200836d4d12d4860d1c1280be307d06645959749557deb45d12599209'


class D(dict):
	def __getattr__(self, key):
		return self.get(key)

	def __setattr__(self, key, value):
		self[key] = value


class TestSiteBranding(unittest.TestCase):
	def setUp(self):
		self.singles = {}
		self.rows = {"Address": [], "Dynamic Link": [], "Retail Store Location": []}
		self.company = D(company_name="Example Ltd", website="https://example.org", phone_no="555", email="",
		                 country="France", tax_id=None)
		f = types.ModuleType("frappe")
		f.conf = D(host_name="shop.example")

		def get_value(dt, name, field=None, as_dict=False, **kwargs):
			if dt == "Company":
				if isinstance(field, (list, tuple)):
					return D({key: self.company.get(key) for key in field})
				return self.company.get(field)
			if dt == "POS Profile":
				return "Example Ltd"
			for row in self.rows.get(dt, []):
				if row.get("name") == name:
					return row
			return None

		def get_all(dt, filters=None, fields=None, pluck=None, **kwargs):
			rows = [
				row for row in self.rows.get(dt, [])
				if all(row.get(k) == v for k, v in (filters or {}).items())
			]
			return [row.get(pluck) for row in rows] if pluck else rows

		def get_doc(values):
			row = D(values)
			row["db_insert"] = None

			class Record:
				def db_insert(inner):
					self.rows[values["doctype"]].append(row)

			return Record()

		f.db = D(
			get_single_value=lambda dt, field: self.singles.get((dt, field)),
			set_single_value=lambda dt, field, value, **kw: self.singles.__setitem__((dt, field), value),
			get_value=get_value,
		)
		f.get_all = get_all
		f.get_doc = get_doc
		f.generate_hash = lambda length=10: "hash"
		u = types.ModuleType("frappe.utils")
		u.flt = lambda value: float(value or 0)
		u.get_datetime = lambda value: value
		patcher = mock.patch.dict(sys.modules, {"frappe": f, "frappe.utils": u})
		patcher.start()
		self.addCleanup(patcher.stop)
		import retail_store
		import retail_store.pos as pos
		names = [
			("retail_store.site_branding", retail_store, "site_branding"),
			("retail_store.pos.receipt", pos, "receipt"),
			("retail_store.patches.v0_8.seed_branding", None, None),
		]
		for full, parent, attr in names:
			sys.modules.pop(full, None)
			self.addCleanup(sys.modules.pop, full, None)
			if parent is not None:
				missing = object()
				previous = getattr(parent, attr, missing)

				def restore(parent=parent, attr=attr, previous=previous, missing=missing):
					if previous is missing:
						if hasattr(parent, attr):
							delattr(parent, attr)
					else:
						setattr(parent, attr, previous)

				self.addCleanup(restore)
		self.b = importlib.import_module("retail_store.site_branding")
		self.receipt = importlib.import_module("retail_store.pos.receipt")
		self.patch = importlib.import_module("retail_store.patches.v0_8.seed_branding")

	def render(self, source=None):
		source = source or (APP / "templates/print/pos_receipt.html").read_text()
		doc = D(
			company="Example Ltd", items=[D(qty=1, retail_line_note="", item_name="Item", item_code="I1",
			amount=10, rate=10)], payments=[], taxes=[], write_off_amount=0, total=10, net_total=10,
			discount_total=0, pos_profile="Register", owner="staff", name="INV-1",
			rounded_total=0, grand_total=10, outstanding_amount=10, change_amount=0, remarks="",
		)
		doc = types.SimpleNamespace(**doc)
		rr = self.receipt
		return Environment().from_string(source).render(
			doc=doc,
			is_gift_receipt=lambda: False,
			receipt_logo=lambda company: "/files/logo.png",
			receipt_legal_name=rr.receipt_legal_name,
			receipt_gst_number=rr.receipt_gst_number,
			cashier_first_name=lambda user: "Ana",
			receipt_datetime=lambda doc: "Dec 31, 10:00",
			payment_datetime=lambda doc: "Dec 31, 10:00",
			receipt_tax_label=lambda tax: "GST",
			code128_svg=lambda name: "",
			retail_branding=self.b.retail_branding,
		)

	def test_app_has_no_hardcoded_business_details(self):
		pattern = re.compile(
			r"craftedgoods\.ca|510[ +]77[ +]Ave|25[ +]Greenbriar|T2H[ +]?1C3|T3B[ +]?5X4|2624691|728699950",
			re.I,
		)
		found = []
		for path in sorted(APP.rglob("*")):
			if not path.is_file() or "__pycache__" in path.parts:
				continue
			relative = path.relative_to(APP)
			if "tests" in relative.parts or relative.as_posix() == "migration_data/branding.json":
				continue
			if path.suffix not in {".py", ".json", ".html", ".js", ".md", ".txt", ".csv", ".css"}:
				continue
			content = path.read_text(encoding="utf-8")
			if path.suffix == ".json":
				content = json.dumps(json.loads(content), ensure_ascii=False)
			for match in pattern.finditer(content):
				found.append(f"{relative}: {match.group(0)}")
		self.assertEqual(found, [])

	def test_migration_only_fills_empty_values(self):
		self.singles[("Retail Store Settings", "site_brand_name")] = "My Shop"
		self.patch.execute()
		self.assertEqual(self.singles[("Retail Store Settings", "site_brand_name")], "My Shop")
		self.assertEqual(self.singles[("Retail Store Settings", "brand_short_name")], "Crafted")
		self.assertEqual(self.singles[("Retail Store Settings", "public_portal_url")], "https://shop.example")
		rows = self.rows["Retail Store Location"]
		self.assertEqual(len(rows), 2)
		self.patch.execute()
		self.assertEqual(len(self.rows["Retail Store Location"]), 2)
		self.assertIn(
			"retail_store.patches.v0_8.seed_branding",
			(APP / "patches.txt").read_text().split("[post_model_sync]")[1],
		)

	def test_migrated_receipt_is_identical(self):
		self.patch.execute()
		rendered = self.render()
		self.assertEqual(hashlib.sha256(rendered.encode()).hexdigest(), OLD_RECEIPT)
		self.company.tax_id = "COMPANY-TAX"
		self.assertEqual(self.receipt.receipt_gst_number("Example Ltd"), "COMPANY-TAX")

	def test_new_site_uses_company_data_and_omits_empty_elements(self):
		settings = json.loads(
			(APP / "retail_store/doctype/retail_store_settings/retail_store_settings.json").read_text()
		)
		fields = {f["fieldname"]: f for f in settings["fields"]}
		seed = json.loads((APP / "migration_data/branding.json").read_text())
		for name in list(seed["settings"]) + ["public_portal_url", "store_locations"]:
			self.assertIn(name, settings["field_order"])
			self.assertIn(fields[name].get("default"), (None, "", "0"), name)
		rendered = self.render()
		self.assertIn("Example Ltd", rendered)
		self.assertIn("https://example.org", rendered)
		for absent in ("Instagram", "GST/HST", "Return/Exchange Policy", "crafted", "Calgary"):
			self.assertNotIn(absent.lower(), rendered.lower())

		self.rows["Address"].append(D(name="A1", address_title="Main", address_line1="8 King Street",
		                              city="Lyon", state="", pincode="", country="France"))
		self.rows["Dynamic Link"].append(D(parent="A1", parenttype="Address", link_doctype="Company",
		                                   link_name="Example Ltd"))
		self.assertEqual(
			self.b.customer_defaults("Register"),
			{"city": "Lyon", "province": "", "country": "France"},
		)
		self.assertEqual(self.b.retail_branding("Example Ltd")["locations"][0]["address"], "8 King Street, Lyon")
		self.assertEqual(self.b.prefixed("14:05: today"), "14:05: today")

	def test_configured_values_are_escaped(self):
		self.singles[("Retail Store Settings", "brand_tagline")] = "<script>x</script>"
		self.singles[("Retail Store Settings", "brand_short_name")] = "Shop"
		self.singles[("Retail Store Settings", "default_customer_city")] = "Paris"
		self.assertIn("&lt;script&gt;", self.render())
		self.assertEqual(self.b.prefixed("Daily Sales Report"), "Shop Daily Sales Report")
		self.assertEqual(self.b.customer_defaults()["city"], "Paris")


	def test_online_shop_shipping_uses_settings(self):
		f = sys.modules["frappe"]
		f._ = lambda value: value
		sys.modules["frappe.utils"].cint = lambda value: int(value or 0)
		sys.modules["frappe.utils"].fmt_money = lambda value: str(value)
		sys.modules["frappe.utils"].nowdate = lambda: "2026-12-31"
		import retail_store.webshop as webshop
		names = ("retail_store.webshop.checkout", "retail_store.webshop.cart")
		for name in names:
			sys.modules.pop(name, None)
			self.addCleanup(sys.modules.pop, name, None)
		f.whitelist = lambda *args, **kwargs: (lambda fn: fn)
		checkout = importlib.import_module("retail_store.webshop.checkout")
		self.assertEqual([m["id"] for m in checkout.shipping_methods(20, None, None)], ["pickup"])
		self.patch.execute()
		initial = checkout.shipping_methods(20, None, None)
		self.assertEqual([m["id"] for m in initial], ["pickup", "calgary", "canada"])
		self.assertEqual(initial[0]["label"], "Pick up at the Calgary Farmers' Market (West or South)")
		self.assertEqual(initial[1]["note"], "Free on orders $50+")
		self.assertEqual(initial[2]["note"], "Free on orders $150+")
		local = checkout.shipping_methods(60, "AB", "T2H 1C3")
		self.assertTrue(local[1]["available"])
		other = checkout.shipping_methods(160, "ON", "M5V 1A1")
		self.assertEqual([m["id"] for m in other], ["pickup", "canada"])
		self.assertTrue(other[1]["available"])

if __name__ == "__main__":
	unittest.main()
