"""Idempotent Webshop setup for the online shop.

Runs from retail_store after_migrate. It turns on Webshop checkout, connects the
payment gateways (Helcim first, then PayPal and Stripe), creates the clearing
accounts those gateways post to, points the storefront categories at real
category pages, and fixes the public navigation labels and links.

Existing site values are kept unless they block checkout. Nothing here charges
a card or calls a payment gateway.
"""

from __future__ import annotations

import json
import os

import frappe
from frappe.utils import cint, flt

TEST_ITEM_CODE = "HELCIM-TEST-1"
TEST_ITEM_NAME = "Helcim checkout test - $1"
TEST_ITEM_ROUTE = "products/helcim-checkout-test-1"

# Storefront category label -> (Item Group name, route). Labels match the
# Website Settings top bar and the Shop Front category tiles.
CATEGORIES = [
	("Corporate Gift Boxes", "Corporate Gift Boxes", "corporate-gift-boxes"),
	("Jewelry", "Jewelry", "jewelry"),
	("Kitchen", "Kitchen", "kitchen"),
	("Gift Boxes", "Gift Boxes", "gift-boxes"),
	("Gift Guide", "Gift Guide", "gift-guide"),
	("Accessories", "Accessories", "accessories"),
	("Apparel", "Apparel", "apparel"),
	("Bath & Beauty", "Bath & Beauty", "bath-beauty"),
	("Greeting Cards", "Greeting Cards", "greeting-cards"),
	("Home", "Home", "home"),
	("Kids", "Kids", "kids"),
	("Lifestyle", "Lifestyle", "lifestyle"),
	("Stationery", "Stationery", "stationery"),
]

# Ecwid categories that belong under a storefront category. The Ecwid export
# has sub-categories (Earrings, Rings, Socks...) that the storefront shows
# inside the matching top-level category.
CATEGORY_SOURCES = {
	"Jewelry": ["Jewelry", "Earrings", "Rings", "Necklaces", "Bracelets & Anklets"],
	"Kitchen": ["Kitchen", "Kitchen & Pantry", "Drinkware & Tableware", "Cleaning & Laundry"],
	"Kids": ["Kids", "Kids Socks", "Baby", "Baby Accessories", "Children's Books", "Children's Clothing"],
	"Apparel": ["Apparel", "Socks"],
	"Greeting Cards": ["Greeting Cards", "Holiday Cards"],
	"Gift Guide": [
		"Gifts Under $25",
		"Gifts Under $50",
		"Gifts Under $75",
		"Gifts Under $100",
		"Gifts Under $150",
		"Stocking Stuffers",
	],
}

WORK_WITH_US_ROUTE = "/job_application/new"


def _company() -> str | None:
	company = frappe.db.get_single_value("Webshop Settings", "company")
	if company and frappe.db.exists("Company", company):
		return company
	companies = frappe.get_all("Company", pluck="name", limit=2)
	return companies[0] if len(companies) == 1 else (frappe.defaults.get_global_default("company") or None)


def _abbr(company: str) -> str:
	return frappe.db.get_value("Company", company, "abbr")


def find_clearing_account(company: str, label: str) -> str | None:
	"""Find this company's existing "<label> Clearing" account without creating anything."""
	abbr = _abbr(company)
	name = f"{label} Clearing - {abbr}"
	rows = frappe.get_all(
		"Account",
		filters={"company": company},
		or_filters=[["name", "=", name], ["account_name", "=", f"{label} Clearing"]],
		fields=["name", "company", "is_group"],
	)
	if not rows:
		return None
	if len(rows) > 1:
		frappe.throw(f"More than 1 {label} Clearing account exists for {company}: " + ", ".join(r.name for r in rows))
	if cint(rows[0].is_group):
		frappe.throw(f"Account {rows[0].name} is a group account and cannot receive payments.")
	return rows[0].name


def ensure_clearing_account(company: str, label: str, like: str = "Helcim Clearing") -> str | None:
	"""Return "<label> Clearing - <abbr>", creating it beside Helcim Clearing if missing."""
	abbr = _abbr(company)
	name = f"{label} Clearing - {abbr}"
	existing = find_clearing_account(company, label)
	if existing:
		return existing
	if frappe.db.exists("Account", name):
		frappe.throw(f"Account {name} belongs to another company.")
	sibling = frappe.db.get_value(
		"Account", {"company": company, "account_name": f"{like}"}, ["parent_account", "account_type"], as_dict=True
	)
	parent = sibling.parent_account if sibling else frappe.db.get_value(
		"Account", {"company": company, "account_type": "Bank", "is_group": 1}, "name"
	)
	if not parent:
		return None
	doc = frappe.get_doc(
		{
			"doctype": "Account",
			"account_name": f"{label} Clearing",
			"company": company,
			"parent_account": parent,
			"account_type": (sibling.account_type if sibling and sibling.account_type else "Bank"),
			"is_group": 0,
		}
	)
	doc.insert(ignore_permissions=True)
	return doc.name


def _ensure_gateway(gateway: str, settings: str) -> None:
	if frappe.db.exists("Payment Gateway", gateway):
		return
	frappe.get_doc(
		{
			"doctype": "Payment Gateway",
			"gateway": gateway,
			"gateway_settings": settings,
			"gateway_controller": settings,
		}
	).insert(ignore_permissions=True)


def _ensure_gateway_account(gateway: str, company: str, account: str, default: bool = False) -> str | None:
	if not account or not frappe.db.exists("Account", account):
		return None
	existing = frappe.db.get_value(
		"Payment Gateway Account", {"payment_gateway": gateway, "company": company}, "name"
	)
	if existing:
		return existing
	currency = frappe.db.get_value("Account", account, "account_currency") or "CAD"
	doc = frappe.get_doc(
		{
			"doctype": "Payment Gateway Account",
			"payment_gateway": gateway,
			"company": company,
			"payment_account": account,
			"currency": currency,
			"is_default": 1 if default else 0,
		}
	)
	doc.insert(ignore_permissions=True)
	return doc.name


def setup_payment_gateways(company: str, preserve_credentials: bool = False) -> dict:
	"""Create gateway accounts. PayPal and Stripe stay unusable until credentials are entered."""
	result = {}
	abbr = _abbr(company)
	helcim_account = f"Helcim Clearing - {abbr}"
	if frappe.db.exists("DocType", "Helcim Online Settings"):
		_ensure_gateway("Helcim", "Helcim Online Settings")
		helcim_account = ensure_clearing_account(company, "Helcim")
		result["Helcim"] = _ensure_gateway_account("Helcim", company, helcim_account, default=True)
		if not preserve_credentials:
			_enable_helcim_online()

	# PayPal and Stripe come from the payments app. Their settings stay empty
	# (and PayPal in sandbox) until Leonardo enters credentials.
	if frappe.db.exists("DocType", "PayPal Settings"):
		paypal_account = ensure_clearing_account(company, "PayPal")
		# The payments app creates the PayPal gateway only when PayPal Settings is saved.
		_ensure_gateway("PayPal", "PayPal Settings")
		result["PayPal"] = _ensure_gateway_account("PayPal", company, paypal_account)
		if not preserve_credentials and not cint(frappe.db.get_single_value("PayPal Settings", "paypal_sandbox")) and not frappe.db.get_single_value(
			"PayPal Settings", "api_username"
		):
			frappe.db.set_single_value("PayPal Settings", "paypal_sandbox", 1)
	if frappe.db.exists("DocType", "Stripe Settings"):
		stripe_account = ensure_clearing_account(company, "Stripe")
		# Stripe Settings is not a single: each record is named by its gateway name,
		# and the payments app registers the gateway as "Stripe-<gateway name>".
		stripe_settings = frappe.db.get_value("Stripe Settings", {}, "name")
		if not stripe_settings:
			doc = frappe.get_doc({"doctype": "Stripe Settings", "gateway_name": "Stripe"})
			doc.flags.ignore_mandatory = True
			doc.insert(ignore_permissions=True)
			stripe_settings = doc.name
		gateway = f"Stripe-{stripe_settings}"
		if not frappe.db.exists("Payment Gateway", gateway):
			frappe.get_doc(
				{
					"doctype": "Payment Gateway",
					"gateway": gateway,
					"gateway_settings": "Stripe Settings",
					"gateway_controller": stripe_settings,
				}
			).insert(ignore_permissions=True)
		stripe_pga = _ensure_gateway_account(gateway, company, stripe_account)
		# An earlier setup let the gateway account point at an account named after
		# the gateway. Move it to Stripe Clearing and drop that unused account.
		if stripe_pga and stripe_account and frappe.db.exists("Account", stripe_account):
			current = frappe.db.get_value("Payment Gateway Account", stripe_pga, "payment_account")
			wrong = f"{gateway} - {abbr}"
			if current != stripe_account:
				frappe.db.set_value("Payment Gateway Account", stripe_pga, "payment_account", stripe_account)
			if current == wrong and frappe.db.exists("Account", wrong) and not frappe.db.exists("GL Entry", {"account": wrong}):
				frappe.delete_doc("Account", wrong, ignore_permissions=True, force=True)
		result["Stripe"] = stripe_pga
		helcim_pga = frappe.db.get_value("Payment Gateway Account", {"payment_gateway": "Helcim", "company": company}, "name")
		if helcim_pga and not cint(frappe.db.get_value("Payment Gateway Account", helcim_pga, "is_default")):
			frappe.db.set_value("Payment Gateway Account", {"company": company, "is_default": 1}, "is_default", 0)
			frappe.db.set_value("Payment Gateway Account", helcim_pga, "is_default", 1)
	return result


def _enable_helcim_online() -> None:
	"""Turn on Helcim online payments, reusing the POS Helcim API token if none is set."""
	settings = frappe.get_single("Helcim Online Settings")
	changed = False
	if not cint(settings.enabled):
		settings.enabled = 1
		changed = True
	if not settings.currency:
		settings.currency = "CAD"
		changed = True
	if not settings.get_password("api_token", raise_exception=False):
		pos_token = None
		if frappe.db.exists("DocType", "Helcim Settings"):
			pos_token = frappe.get_single("Helcim Settings").get_password("api_token", raise_exception=False)
		if pos_token:
			settings.api_token = pos_token
			changed = True
	if changed:
		settings.flags.ignore_permissions = True
		settings.save(ignore_permissions=True)


def setup_webshop_settings(gateways: dict) -> None:
	if not frappe.db.exists("DocType", "Webshop Settings"):
		return
	ws = frappe.get_single("Webshop Settings")
	changed = False
	helcim = gateways.get("Helcim")
	if helcim and ws.payment_gateway_account != helcim and not ws.payment_gateway_account:
		ws.payment_gateway_account = helcim
		changed = True
	if ws.payment_gateway_account and not cint(ws.enable_checkout):
		ws.enable_checkout = 1
		changed = True
	if not cint(ws.hide_variants):
		# Show one card per product (the template), not one per variant.
		ws.hide_variants = 1
		changed = True
	if ws.payment_success_url != "Orders":
		ws.payment_success_url = "Orders"
		changed = True
	if changed:
		ws.flags.ignore_permissions = True
		ws.save(ignore_permissions=True)


def _load_category_map() -> dict:
	path = os.path.join(os.path.dirname(__file__), "category_map.json")
	if not os.path.exists(path):
		return {}
	with open(path, encoding="utf-8") as f:
		return json.load(f)


def setup_categories() -> dict:
	"""Create storefront Item Groups, assign Website Items, publish catalog items, fix links."""
	if not frappe.db.exists("DocType", "Website Item"):
		return {}
	data = _load_category_map()
	wi_categories = data.get("wi_categories") or {}
	ecwid_items = {str(c).strip().casefold() for c in (data.get("ecwid_items") or [])}
	website_by_code = {}
	for row in frappe.get_all("Website Item", fields=["name", "item_code"], limit_page_length=0):
		website_by_code.setdefault(str(row.item_code or "").strip().casefold(), row.name)

	groups = {}
	for label, group, route in CATEGORIES:
		if not frappe.db.exists("Item Group", group):
			frappe.get_doc(
				{
					"doctype": "Item Group",
					"item_group_name": group,
					"parent_item_group": "All Item Groups",
					"is_group": 0,
					"show_in_website": 1,
					"route": route,
				}
			).insert(ignore_permissions=True)
		else:
			values = {}
			if not cint(frappe.db.get_value("Item Group", group, "show_in_website")):
				values["show_in_website"] = 1
			if not frappe.db.get_value("Item Group", group, "route"):
				values["route"] = route
			if values:
				frappe.db.set_value("Item Group", group, values)
		groups[label] = group

	# Which storefront categories each Website Item belongs to.
	assigned = 0
	for wi_name_code, cats in wi_categories.items():
		wi = website_by_code.get(str(wi_name_code or "").strip().casefold())
		if not wi:
			continue
		wanted = set()
		for label, group, route in CATEGORIES:
			sources = CATEGORY_SOURCES.get(label, [label])
			if any(c in cats for c in sources):
				wanted.add(group)
		if not wanted:
			continue
		have = set(
			frappe.get_all(
				"Website Item Group",
				filters={"parent": wi, "parenttype": "Website Item"},
				pluck="item_group",
			)
		)
		missing = wanted - have
		if not missing:
			continue
		doc = frappe.get_doc("Website Item", wi)
		for group in sorted(missing):
			doc.append("website_item_groups", {"item_group": group})
		doc.flags.ignore_permissions = True
		doc.save(ignore_permissions=True)
		assigned += 1

	# Publish catalog items that are in the Ecwid shop, except variants (their
	# template is shown instead) so each product appears once.
	published = 0
	for row in frappe.get_all(
		"Website Item",
		filters={"published": 0},
		fields=["name", "item_code", "variant_of", "route"],
	):
		if str(row.item_code or "").strip().casefold() not in ecwid_items or row.variant_of or not row.route:
			continue
		if cint(frappe.db.get_value("Item", row.item_code, "disabled")):
			continue
		frappe.db.set_value("Website Item", row.name, "published", 1)
		frappe.db.set_value("Item", row.item_code, "published_in_website", 1)
		published += 1

	_point_links_to_categories(groups)
	return {"assigned": assigned, "published": published}


def _point_links_to_categories(groups: dict) -> None:
	routes = {label: "/" + route for label, group, route in CATEGORIES}
	if frappe.db.exists("DocType", "Shop Front"):
		front = frappe.get_single("Shop Front")
		changed = False
		for row in front.categories:
			target = "/all-products" if row.label == "All Products" else routes.get(row.label)
			if target and row.link != target and (row.link or "").rstrip("/") in ("/all-products", ""):
				row.link = target
				changed = True
		if changed:
			front.flags.ignore_permissions = True
			front.save(ignore_permissions=True)
	for row in frappe.get_all(
		"Top Bar Item",
		filters={"parent": "Website Settings", "parentfield": "top_bar_items"},
		fields=["name", "label", "url"],
	):
		target = routes.get(row.label)
		if target and (row.url or "").rstrip("/") == "/all-products":
			frappe.db.set_value("Top Bar Item", row.name, "url", target)


def setup_navigation() -> None:
	"""Keep navigation in sync; legacy job-application links are replaced by the branding migration patch."""
	if frappe.db.exists("DocType", "Shop Front"):
		pass


def ensure_custom_fields() -> None:
	from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

	fields = {}
	if frappe.db.exists("DocType", "Website Item"):
		fields["Website Item"] = [
			{
				"fieldname": "hide_from_catalog",
				"label": "Hide From Catalog",
				"fieldtype": "Check",
				"insert_after": "published",
				"description": "Published, reachable by direct link, but not shown in listings or categories.",
			}
		]
	if frappe.db.exists("DocType", "Payment Request"):
		fields["Payment Request"] = [
			{
				"fieldname": "webshop_return_url",
				"label": "Webshop Return URL",
				"fieldtype": "Data",
				"insert_after": "payment_url",
				"read_only": 1,
				"no_copy": 1,
			}
		]
	if fields:
		create_custom_fields(fields, ignore_validate=True)


def ensure_test_item() -> str | None:
	"""Create the $1 Helcim checkout test item, published but hidden from listings."""
	if not frappe.db.exists("DocType", "Website Item"):
		return None
	company = _company()
	if not frappe.db.exists("Item", TEST_ITEM_CODE):
		group = "Services" if frappe.db.exists("Item Group", "Services") else "All Item Groups"
		frappe.get_doc(
			{
				"doctype": "Item",
				"item_code": TEST_ITEM_CODE,
				"item_name": TEST_ITEM_NAME,
				"item_group": group,
				"stock_uom": "Nos",
				"is_stock_item": 0,
				"is_sales_item": 1,
				"include_item_in_manufacturing": 0,
				"description": "Temporary item for the $1 Helcim checkout test. Remove with retail_store.webshop.setup.remove_test_item.",
			}
		).insert(ignore_permissions=True)
	price_list = frappe.db.get_single_value("Webshop Settings", "price_list") or "Standard Selling"
	price = frappe.db.get_value("Item Price", {"item_code": TEST_ITEM_CODE, "price_list": price_list}, "name")
	if price:
		if flt(frappe.db.get_value("Item Price", price, "price_list_rate")) != 1:
			frappe.db.set_value("Item Price", price, "price_list_rate", 1)
	else:
		frappe.get_doc(
			{
				"doctype": "Item Price",
				"item_code": TEST_ITEM_CODE,
				"price_list": price_list,
				"price_list_rate": 1,
				"selling": 1,
			}
		).insert(ignore_permissions=True)
	wi = frappe.db.get_value("Website Item", {"item_code": TEST_ITEM_CODE}, "name")
	if not wi:
		doc = frappe.get_doc(
			{
				"doctype": "Website Item",
				"item_code": TEST_ITEM_CODE,
				"web_item_name": TEST_ITEM_NAME,
				"published": 1,
				"route": TEST_ITEM_ROUTE,
				"hide_from_catalog": 1,
				"short_description": "Test item for the Helcim checkout. Not a product for sale.",
			}
		)
		doc.insert(ignore_permissions=True)
		wi = doc.name
	else:
		frappe.db.set_value("Website Item", wi, {"published": 1, "hide_from_catalog": 1, "route": TEST_ITEM_ROUTE})
	return wi


def remove_test_item() -> None:
	"""Remove the $1 test item. Past orders that used it keep their lines only if not linked; run after test orders are cancelled if needed."""
	wi = frappe.db.get_value("Website Item", {"item_code": TEST_ITEM_CODE}, "name")
	if wi:
		frappe.delete_doc("Website Item", wi, ignore_permissions=True, force=True)
	for price in frappe.get_all("Item Price", filters={"item_code": TEST_ITEM_CODE}, pluck="name"):
		frappe.delete_doc("Item Price", price, ignore_permissions=True, force=True)
	if frappe.db.exists("Item", TEST_ITEM_CODE):
		try:
			frappe.delete_doc("Item", TEST_ITEM_CODE, ignore_permissions=True)
		except Exception:
			frappe.db.set_value("Item", TEST_ITEM_CODE, "disabled", 1)
	frappe.db.commit()


def setup_all(company: str | None = None, preserve_credentials: bool = False, include_test_item: bool = True) -> None:
	"""Set up the online shop.

	The cutover migration passes preserve_credentials=True: gateway keys are
	entered by hand, so that run does not read, copy or change them.
	"""
	if "webshop" not in frappe.get_installed_apps():
		return
	ensure_custom_fields()
	if company:
		if not frappe.db.exists("Company", company):
			frappe.throw(f"Company {company} was not found.")
		if not frappe.db.get_single_value("Webshop Settings", "company"):
			frappe.db.set_single_value("Webshop Settings", "company", company)
	else:
		company = _company()
	gateways = setup_payment_gateways(company, preserve_credentials=preserve_credentials) if company else {}
	setup_webshop_settings(gateways)
	setup_categories()
	setup_navigation()
	if include_test_item:
		ensure_test_item()

