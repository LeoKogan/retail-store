"""Shop listing helpers: hide unsellable templates, extra filters and sorting."""

from __future__ import annotations

import json

import frappe
from frappe.utils import cint, flt


def price_list() -> str:
	return frappe.db.get_single_value("Webshop Settings", "price_list") or "Standard Selling"


def selling_rate(item_code: str) -> float:
	rate = frappe.db.get_value(
		"Item Price",
		{"item_code": item_code, "price_list": price_list(), "selling": 1},
		"price_list_rate",
		order_by="valid_from desc",
	)
	return flt(rate)


def template_has_priced_variant(item_code: str) -> bool:
	variants = frappe.get_all("Item", filters={"variant_of": item_code, "disabled": 0}, pluck="name")
	return any(selling_rate(code) > 0 for code in variants)


def unsellable_templates() -> set[str]:
	"""Published templates with no variant that has a selling price."""
	hidden = set()
	for row in frappe.get_all(
		"Website Item",
		filters={"published": 1, "has_variants": 1},
		fields=["item_code"],
	):
		if not template_has_priced_variant(row.item_code):
			hidden.add(row.item_code)
	return hidden


def website_warehouse(item_code: str | None = None) -> str | None:
	if item_code:
		warehouse = frappe.db.get_value("Website Item", {"item_code": item_code}, "website_warehouse")
		if warehouse:
			return warehouse
	if frappe.get_meta("Webshop Settings").has_field("website_warehouse"):
		return frappe.db.get_single_value("Webshop Settings", "website_warehouse")
	return None


def available_qty(item_code: str) -> float | None:
	"""Stock in the webshop warehouse. None means the item is not a stock item."""
	if not cint(frappe.db.get_value("Item", item_code, "is_stock_item")):
		return None
	warehouse = website_warehouse(item_code)
	if not warehouse:
		return flt(
			frappe.db.sql(
				"select sum(actual_qty) from tabBin where item_code = %s",
				item_code,
			)[0][0]
		)
	if cint(frappe.db.get_value("Warehouse", warehouse, "is_group")):
		children = frappe.get_all("Warehouse", filters={"lft": [">=", frappe.db.get_value("Warehouse", warehouse, "lft")], "rgt": ["<=", frappe.db.get_value("Warehouse", warehouse, "rgt")]}, pluck="name")
		if not children:
			children = [warehouse]
		return flt(
			frappe.db.sql(
				"select sum(actual_qty) from tabBin where item_code = %s and warehouse in %s",
				(item_code, tuple(children)),
			)[0][0]
		)
	return flt(frappe.db.get_value("Bin", {"item_code": item_code, "warehouse": warehouse}, "actual_qty"))


def _item_price(item) -> float:
	code = item.get("item_code")
	if cint(item.get("has_variants")):
		rates = [selling_rate(v) for v in frappe.get_all("Item", filters={"variant_of": code, "disabled": 0}, pluck="name")]
		rates = [r for r in rates if r > 0]
		return min(rates) if rates else 0.0
	return selling_rate(code)


def _in_stock(item) -> bool:
	code = item.get("item_code")
	if cint(item.get("has_variants")):
		for variant in frappe.get_all("Item", filters={"variant_of": code, "disabled": 0}, pluck="name"):
			qty = available_qty(variant)
			if qty is None or qty > 0:
				return True
		return False
	qty = available_qty(code)
	return qty is None or qty > 0


def full_listing(query_args=None) -> dict:
	"""All published listing cards, used when the shopper sorts or filters."""
	if isinstance(query_args, str):
		try:
			query_args = json.loads(query_args)
		except Exception:
			query_args = {}
	query_args = query_args or {}
	filters = {"published": 1}
	if cint(frappe.db.get_single_value("Webshop Settings", "hide_variants")):
		filters["variant_of"] = ("is", "not set")
	fields = [
		"web_item_name",
		"name",
		"item_name",
		"item_code",
		"website_image",
		"variant_of",
		"has_variants",
		"item_group",
		"route",
		"website_warehouse",
		"creation",
		"modified",
	]
	items = frappe.get_all("Website Item", filters=filters, fields=fields, limit_page_length=0)
	item_group = query_args.get("item_group")
	if item_group:
		grouped = set(
			frappe.get_all(
				"Website Item Group",
				filters={"item_group": item_group, "parenttype": "Website Item"},
				pluck="parent",
			)
			or []
		)
		items = [i for i in items if i.get("item_group") == item_group or i.get("name") in grouped]
	search = query_args.get("search")
	if search:
		needle = str(search).lower()
		items = [
			i
			for i in items
			if needle in (i.get("web_item_name") or "").lower()
			or needle in (i.get("item_name") or "").lower()
			or needle in (i.get("item_code") or "").lower()
		]
	return {"items": items, "items_count": len(items), "settings": {"products_per_page": cint(frappe.db.get_single_value("Webshop Settings", "products_per_page")) or 6}, "filters": {}, "sub_categories": []}


def apply_listing_options(result, query_args=None):
	"""Filter, sort and count listing items after the Webshop query."""
	if not isinstance(result, dict):
		return result
	if isinstance(query_args, str):
		try:
			query_args = json.loads(query_args)
		except Exception:
			query_args = {}
	query_args = query_args or {}
	items = list(result.get("items") or [])
	hidden = unsellable_templates()
	if frappe.get_meta("Website Item").has_field("hide_from_catalog"):
		hidden.update(frappe.get_all("Website Item", filters={"hide_from_catalog": 1}, pluck="item_code") or [])
	if hidden:
		items = [i for i in items if i.get("item_code") not in hidden]

	min_price = query_args.get("min_price")
	max_price = query_args.get("max_price")
	in_stock = cint(query_args.get("in_stock"))
	category = query_args.get("category") or query_args.get("item_group")
	if category and not query_args.get("item_group"):
		items = [i for i in items if (i.get("item_group") or "") == category]
	if min_price not in (None, ""):
		floor = flt(min_price)
		items = [i for i in items if _item_price(i) >= floor]
	if max_price not in (None, ""):
		ceiling = flt(max_price)
		items = [i for i in items if _item_price(i) <= ceiling]
	if in_stock:
		items = [i for i in items if _in_stock(i)]

	sort = (query_args.get("sort") or "").strip()
	if sort == "name":
		items.sort(key=lambda i: (i.get("web_item_name") or i.get("item_name") or "").lower())
	elif sort == "price":
		items.sort(key=_item_price)
	elif sort == "price_desc":
		items.sort(key=_item_price, reverse=True)
	elif sort == "newest":
		items.sort(key=lambda i: str(i.get("creation") or i.get("modified") or ""), reverse=True)

	result["items"] = items
	result["items_count"] = len(items) if (hidden or min_price or max_price or in_stock or sort or (category and not query_args.get("item_group"))) else result.get("items_count", len(items))
	if hidden or min_price not in (None, "") or max_price not in (None, "") or in_stock or sort:
		result["items_count"] = len(items)
	return result
