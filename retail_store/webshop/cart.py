"""Cart for the online shop, for guests and signed-in shoppers.

The standard Webshop cart refuses guests ("Login to access") and, with checkout
off, runs the quotation flow ("Add to Quote", "Request for Quote"). This module
keeps a cart in Webshop Guest Cart, keyed by a random cookie for guests or by
the user for signed-in shoppers, and prices it from the Webshop price list plus
GST from the company's default sales taxes template.
"""

from __future__ import annotations

import json
import secrets

import frappe
from frappe import _
from frappe.utils import cint, flt, fmt_money

CART_COOKIE = "crafted_cart"
TEST_ITEM_CODE = "HELCIM-TEST-1"


def webshop_settings():
	return frappe.get_cached_doc("Webshop Settings")


def company() -> str:
	return webshop_settings().company or frappe.defaults.get_global_default("company")


def price_list() -> str:
	return webshop_settings().price_list or "Standard Selling"


def _cookie_token() -> str | None:
	request = getattr(frappe.local, "request", None)
	if not request:
		return None
	return request.cookies.get(CART_COOKIE)


def _set_cookie(token: str) -> None:
	if getattr(frappe.local, "cookie_manager", None):
		frappe.local.cookie_manager.set_cookie(CART_COOKIE, token, max_age=60 * 60 * 24 * 30, httponly=True, samesite="Lax")


def get_cart(create: bool = False):
	"""Return the current shopper's open cart document, or None."""
	user = frappe.session.user
	name = None
	if user and user != "Guest":
		name = frappe.db.get_value("Webshop Guest Cart", {"user": user, "status": "Open"}, "name", order_by="modified desc")
		if not name:
			# A guest who signed in keeps the cart they filled as a guest.
			token = _cookie_token()
			if token and frappe.db.exists("Webshop Guest Cart", {"token": token, "status": "Open", "user": "Guest"}):
				frappe.db.set_value("Webshop Guest Cart", token, "user", user)
				name = token
	else:
		token = _cookie_token()
		if token and frappe.db.exists("Webshop Guest Cart", {"token": token, "status": "Open"}):
			owner = frappe.db.get_value("Webshop Guest Cart", token, "user")
			if owner in ("Guest", None, ""):
				name = token
	if name:
		return frappe.get_doc("Webshop Guest Cart", name)
	if not create:
		return None
	token = secrets.token_urlsafe(24)
	doc = frappe.get_doc(
		{
			"doctype": "Webshop Guest Cart",
			"token": token,
			"user": user or "Guest",
			"status": "Open",
			"items_json": "[]",
		}
	)
	doc.insert(ignore_permissions=True)
	if user == "Guest":
		_set_cookie(token)
	else:
		_set_cookie(token)
	return doc


def cart_items(cart) -> list[dict]:
	if not cart:
		return []
	try:
		return json.loads(cart.items_json or "[]")
	except Exception:
		return []


def save_items(cart, items: list[dict]) -> None:
	cart.items_json = json.dumps(items)
	cart.flags.ignore_permissions = True
	cart.save(ignore_permissions=True)
	count = sum(flt(i.get("qty")) for i in items)
	if getattr(frappe.local, "cookie_manager", None):
		frappe.local.cookie_manager.set_cookie("cart_count", str(cint(count)))


def item_rate(item_code: str) -> float:
	rate = frappe.db.get_value(
		"Item Price",
		{"item_code": item_code, "price_list": price_list(), "selling": 1},
		"price_list_rate",
		order_by="valid_from desc",
	)
	return flt(rate)


def gst_rate() -> tuple[float, str | None, str | None]:
	"""GST rate, template and account from the company's default sales taxes template."""
	template = frappe.db.get_value(
		"Sales Taxes and Charges Template", {"company": company(), "is_default": 1, "disabled": 0}, "name"
	)
	if not template:
		return 0.0, None, None
	rows = frappe.get_all(
		"Sales Taxes and Charges",
		filters={"parent": template, "parenttype": "Sales Taxes and Charges Template"},
		fields=["rate", "account_head", "charge_type"],
		order_by="idx",
	)
	rate = sum(flt(r.rate) for r in rows if r.charge_type == "On Net Total")
	account = rows[0].account_head if rows else None
	return rate, template, account


def item_available(item_code: str) -> bool:
	wi = frappe.db.get_value("Website Item", {"item_code": item_code}, ["published", "name"], as_dict=True)
	if not wi or not cint(wi.published):
		return False
	if cint(frappe.db.get_value("Item", item_code, "has_variants")):
		return False
	return not cint(frappe.db.get_value("Item", item_code, "disabled"))


def _allow_not_in_stock() -> bool:
	return bool(cint(webshop_settings().allow_items_not_in_stock))


def validate_qty(item_code: str, qty: float) -> float:
	qty = flt(qty)
	if qty <= 0:
		frappe.throw(_("Enter a quantity of 1 or more."))
	if _allow_not_in_stock():
		return qty
	from retail_store.webshop.catalog import available_qty

	stock = available_qty(item_code)
	if stock is None:
		return qty
	if stock <= 0:
		frappe.throw(_("This product is out of stock."))
	if qty > stock:
		frappe.throw(_("Only {0} left in stock.").format(cint(stock) if stock == cint(stock) else stock))
	return qty


def priced_cart(cart, shipping_amount: float = 0.0, country: str | None = None, province: str | None = None) -> dict:
	currency = frappe.db.get_value("Company", company(), "default_currency") or "CAD"
	lines = []
	subtotal = 0.0
	for row in cart_items(cart):
		code = row.get("item_code")
		qty = flt(row.get("qty"))
		if qty <= 0:
			continue
		wi = frappe.db.get_value(
			"Website Item", {"item_code": code}, ["web_item_name", "route", "website_image"], as_dict=True
		) or frappe._dict()
		rate = item_rate(code)
		amount = flt(rate * qty, 2)
		subtotal += amount
		lines.append(
			{
				"item_code": code,
				"item_name": wi.web_item_name or frappe.db.get_value("Item", code, "item_name") or code,
				"route": wi.route,
				"image": wi.website_image,
				"qty": qty,
				"rate": rate,
				"amount": amount,
				"formatted_rate": fmt_money(rate, currency=currency),
				"formatted_amount": fmt_money(amount, currency=currency),
			}
		)
	if country:
		from retail_store.webshop.country_tax import country_tax

		if province:
			rate, template, account = country_tax(country, province=province)
		else:
			rate, template, account = country_tax(country)
	else:
		rate, template, account = gst_rate()
	shipping_amount = flt(shipping_amount, 2)
	gst = flt((subtotal + shipping_amount) * rate / 100.0, 2)
	total = flt(subtotal + shipping_amount + gst, 2)
	return {
		"lines": lines,
		"count": cint(sum(l["qty"] for l in lines)),
		"currency": currency,
		"subtotal": flt(subtotal, 2),
		"shipping": shipping_amount,
		"gst_rate": rate,
		"tax_label": "HST" if template and "HST" in template else "GST",
		"gst": gst,
		"tax_template": template,
		"tax_account": account,
		"total": total,
		"formatted_subtotal": fmt_money(subtotal, currency=currency),
		"formatted_shipping": fmt_money(shipping_amount, currency=currency),
		"formatted_gst": fmt_money(gst, currency=currency),
		"formatted_total": fmt_money(total, currency=currency),
	}


def _check_item(item_code: str) -> None:
	if not item_code or not item_available(item_code):
		frappe.throw(_("This product is not available in the shop."))


@frappe.whitelist(allow_guest=True, methods=["POST"])
def add_to_cart(item_code: str, qty: float = 1):
	_check_item(item_code)
	qty = flt(qty)
	if qty <= 0:
		frappe.throw(_("Enter a quantity of 1 or more."))
	cart = get_cart(create=True)
	items = cart_items(cart)
	for row in items:
		if row.get("item_code") == item_code:
			row["qty"] = validate_qty(item_code, flt(row.get("qty")) + qty)
			break
	else:
		items.append({"item_code": item_code, "qty": validate_qty(item_code, qty)})
	save_items(cart, items)
	return {"count": priced_cart(cart)["count"]}


@frappe.whitelist(allow_guest=True, methods=["POST"])
def update_cart(item_code: str, qty: float = 0, with_items: int = 0, additional_notes: str | None = None):
	"""Drop-in replacement for the Webshop update_cart, open to guests."""
	qty = flt(qty)
	if qty <= 0:
		frappe.throw(_("Enter a quantity of 1 or more. Use Remove to take the item out of the cart."))
	_check_item(item_code)
	qty = validate_qty(item_code, qty)
	cart = get_cart(create=True)
	if not cart:
		return {"name": None, "count": 0}
	items = cart_items(cart)
	for row in items:
		if row.get("item_code") == item_code:
			row["qty"] = qty
			break
	else:
		items.append({"item_code": item_code, "qty": qty})
	save_items(cart, items)
	return {"name": cart.name, "count": priced_cart(cart)["count"]}


@frappe.whitelist(allow_guest=True, methods=["POST"])
def remove_from_cart(item_code: str):
	"""Remove a line. Quantity 0 on update_cart is rejected so a typed 0 cannot drop the line."""
	cart = get_cart()
	if not cart:
		return {"name": None, "count": 0}
	items = [r for r in cart_items(cart) if r.get("item_code") != item_code]
	save_items(cart, items)
	return {"name": cart.name, "count": priced_cart(cart)["count"]}


@frappe.whitelist(allow_guest=True)
def cart_count():
	cart = get_cart()
	return priced_cart(cart)["count"] if cart else 0


def hidden_catalog_items() -> list[str]:
	if not frappe.get_meta("Website Item").has_field("hide_from_catalog"):
		return []
	return frappe.get_all("Website Item", filters={"hide_from_catalog": 1}, pluck="item_code")


@frappe.whitelist(allow_guest=True)
def search_products(query):
	"""Webshop search without hidden catalog items or unsellable templates."""
	from webshop.templates.pages.product_search import search as original

	result = original(query) or {}
	hidden = set(hidden_catalog_items())
	from retail_store.webshop.catalog import unsellable_templates

	hidden.update(unsellable_templates())
	if hidden:
		result["product_results"] = [
			row for row in (result.get("product_results") or []) if row.get("item_code") not in hidden
		]
	return result


@frappe.whitelist(allow_guest=True)
def get_product_filter_data(query_args=None):
	"""Webshop listing without items marked Hide From Catalog (the $1 test item)."""
	from webshop.webshop.api import get_product_filter_data as original

	if isinstance(query_args, str):
		try:
			query_args = json.loads(query_args)
		except Exception:
			query_args = {}
	query_args = query_args or {}
	extras = any(query_args.get(k) not in (None, "", 0, "0") for k in ("sort", "min_price", "max_price", "in_stock"))
	if extras:
		from retail_store.webshop.catalog import apply_listing_options, full_listing

		result = apply_listing_options(full_listing(query_args), query_args)
		settings = (result or {}).get("settings") or {}
		page = cint(getattr(settings, "products_per_page", None) or (settings.get("products_per_page") if hasattr(settings, "get") else None) or 6)
		start = cint(query_args.get("start") or 0)
		items = list(result.get("items") or [])
		result["items_count"] = len(items)
		result["items"] = items[start : start + page]
		return result
	result = original(query_args)
	from retail_store.webshop.catalog import apply_listing_options

	return apply_listing_options(result, query_args)
