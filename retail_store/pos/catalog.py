"""Catalog back office: products list, filters, export, and related masters.

Products are ERPNext Items. Price books are Price Lists. Promotions are
Pricing Rules and Promotional Schemes, plus Coupon Codes. Categories are
Item Groups. Tags use Frappe tags on Item. Brands and Suppliers are the
standard masters. Gift cards use the custom Gift Card DocType.
"""

from __future__ import annotations

import csv
import io
import re
from html import unescape

import frappe
from frappe import _
from frappe.utils import cint, flt, strip_html

from retail_store.pos.access import allow_add_product, can_edit_catalog, parse_json, require_catalog


def _selling_price_list() -> str | None:
	return frappe.db.get_single_value("Selling Settings", "selling_price_list") or frappe.db.get_value(
		"Price List", {"selling": 1, "enabled": 1}, "name"
	)


def _retail_price(item_code: str, price_list: str | None) -> float:
	if price_list:
		rate = frappe.db.get_value(
			"Item Price", {"item_code": item_code, "price_list": price_list, "selling": 1}, "price_list_rate"
		)
		if rate is not None:
			return flt(rate)
	return flt(frappe.db.get_value("Item", item_code, "standard_rate"))


def _available(item_code: str) -> float:
	rows = frappe.db.sql(
		"select sum(actual_qty) from `tabBin` where item_code=%s",
		item_code,
	)
	return flt(rows[0][0] if rows else 0)


def _supplier(item_code: str) -> str | None:
	return frappe.db.get_value("Item Supplier", {"parent": item_code}, "supplier")


def _image_url(image: str | None) -> str | None:
	"""A picture address that is safe to show on the page, or None."""
	image = (image or "").strip()
	if image.startswith(("files/", "private/files/")):
		image = "/" + image
	if image.startswith(("/files/", "/private/files/", "/assets/", "https://")):
		return image
	return None


def _images(items) -> dict[str, str | None]:
	"""{item: picture}. A variant without a picture shows its main product's."""
	templates = {item.variant_of for item in items if item.variant_of and not _image_url(item.image)}
	shared = {}
	if templates:
		shared = dict(
			frappe.get_all("Item", filters={"name": ["in", list(templates)]}, fields=["name", "image"], as_list=True)
		)
	return {item.name: _image_url(item.image) or _image_url(shared.get(item.variant_of)) for item in items}


def _published_item_codes() -> set[str]:
	"""Items published online. In ERPNext v16 this lives on Website Item, not Item."""
	if not frappe.db.exists("DocType", "Website Item"):
		return set()
	return set(frappe.get_all("Website Item", filters={"published": 1}, pluck="item_code"))


def _channels(item, published: set[str] | None = None) -> str:
	parts = []
	if not cint(item.disabled) and cint(item.is_sales_item):
		parts.append("In-store")
	if published and item.get("item_code") in published:
		parts.append("Online")
	return ", ".join(parts) or "—"


def _product_filters(filters: dict) -> tuple[dict, list]:
	item_filters = {"has_variants": 0}
	or_filters = []
	status = filters.get("channel_status") or "Active"
	if status == "Active":
		item_filters["disabled"] = 0
	elif status == "Inactive":
		item_filters["disabled"] = 1
	if filters.get("item_group"):
		item_filters["item_group"] = filters["item_group"]
	if filters.get("brand"):
		item_filters["brand"] = filters["brand"]
	if filters.get("channel") == "In-store":
		item_filters["is_sales_item"] = 1
	search = (filters.get("search") or "").strip()
	if search:
		like = f"%{search}%"
		or_filters = [
			["item_code", "like", like],
			["item_name", "like", like],
			["description", "like", like],
		]
	return item_filters, or_filters


def _item_codes_for_extra_filters(filters: dict) -> set[str] | None:
	"""Intersect supplier, tag, barcode / supplier code, and PO number."""
	sets = []
	search = (filters.get("search") or "").strip()
	if search:
		codes = set(frappe.get_all("Item Barcode", filters={"barcode": ["like", f"%{search}%"]}, pluck="parent"))
		codes.update(
			frappe.get_all("Item Supplier", filters={"supplier_part_no": ["like", f"%{search}%"]}, pluck="parent")
		)
		if codes:
			sets.append(codes)
	if filters.get("supplier"):
		sets.append(set(frappe.get_all("Item Supplier", filters={"supplier": filters["supplier"]}, pluck="parent")))
	if filters.get("tag"):
		tag = filters["tag"]
		sets.append(
			set(
				frappe.get_all(
					"Item",
					filters={"_user_tags": ["like", f"%{tag}%"]},
					pluck="name",
				)
			)
		)
	if filters.get("purchase_order"):
		sets.append(
			set(
				frappe.get_all(
					"Purchase Order Item",
					filters={"parent": filters["purchase_order"]},
					pluck="item_code",
				)
			)
		)
	if not sets:
		return None
	out = sets[0]
	for extra in sets[1:]:
		out &= extra
	return out


@frappe.whitelist()
def catalog_boot() -> dict:
	require_catalog()
	return {
		"allow_add_product": allow_add_product(),
		"price_list": _selling_price_list(),
		"categories": frappe.get_all("Item Group", filters={"is_group": 0}, pluck="name", order_by="name"),
		"brands": frappe.get_all("Brand", pluck="name", order_by="name"),
		"suppliers": frappe.get_all("Supplier", filters={"disabled": 0}, pluck="name", order_by="name", limit=500),
		"tags": _all_tags(),
		"company": frappe.db.get_single_value("Global Defaults", "default_company"),
	}


def _all_tags() -> list[str]:
	if frappe.db.exists("DocType", "Tag"):
		return frappe.get_all("Tag", pluck="name", order_by="name", limit=200)
	return []


@frappe.whitelist()
def list_products(filters=None, start: int = 0, limit: int = 50) -> dict:
	require_catalog()
	filters = parse_json(filters, {}) or {}
	item_filters, or_filters = _product_filters(filters)
	extra = _item_codes_for_extra_filters(filters)
	published = _published_item_codes()
	if (filters.get("channel") or "") == "Online":
		extra = published if extra is None else (extra & published)
	if extra is not None:
		if not extra:
			return {"rows": [], "total": 0, "allow_add_product": allow_add_product()}
		item_filters["name"] = ["in", list(extra)]

	total = frappe.db.count("Item", filters=item_filters)
	# db.count ignores or_filters; recount when searching.
	rows = frappe.get_all(
		"Item",
		filters=item_filters,
		or_filters=or_filters or None,
		fields=[
			"name",
			"item_code",
			"item_name",
			"brand",
			"item_group",
			"disabled",
			"is_sales_item",
			"creation",
			"image",
			"variant_of",
			"_user_tags",
		],
		order_by="item_name asc",
		start=cint(start),
		limit=cint(limit) or 50,
	)
	if or_filters:
		total = len(
			frappe.get_all("Item", filters=item_filters, or_filters=or_filters, pluck="name", limit=5000)
		)
	price_list = _selling_price_list()
	images = _images(rows)
	out = []
	for item in rows:
		out.append(
			{
				"name": item.name,
				"item_code": item.item_code,
				"item_name": item.item_name,
				"image": images[item.name],
				"brand": item.brand,
				"supplier": _supplier(item.item_code),
				"available_to_sell": _available(item.item_code),
				"retail_price": _retail_price(item.item_code, price_list),
				"channels": _channels(item, published),
				"created": str(item.creation)[:10],
				"item_group": item.item_group,
				"tags": (item._user_tags or "").strip(","),
				"disabled": item.disabled,
			}
		)
	return {"rows": out, "total": total, "allow_add_product": allow_add_product()}


@frappe.whitelist()
def export_products(filters=None) -> dict:
	require_catalog()
	data = list_products(filters=filters, start=0, limit=5000)
	buf = io.StringIO()
	writer = csv.writer(buf)
	writer.writerow(
		["Product", "SKU", "Brand", "Supplier", "Available to sell", "Retail price", "Channels", "Created", "Category", "Tags"]
	)
	for row in data["rows"]:
		writer.writerow(
			[
				row["item_name"],
				row["item_code"],
				row["brand"] or "",
				row["supplier"] or "",
				row["available_to_sell"],
				row["retail_price"],
				row["channels"],
				row["created"],
				row["item_group"] or "",
				row["tags"] or "",
			]
		)
	return {"filename": "products.csv", "csv": buf.getvalue()}


@frappe.whitelist()
def get_product(item_code: str) -> dict:
	require_catalog()
	item = frappe.get_doc("Item", item_code)
	price_list = _selling_price_list()
	return {
		"item_code": item.item_code,
		"item_name": item.item_name,
		"item_group": item.item_group,
		"brand": item.brand,
		"description": item.description,
		"disabled": item.disabled,
		"is_sales_item": item.is_sales_item,
		"show_in_website": 1 if item.item_code in _published_item_codes() else 0,
		"barcodes": [b.barcode for b in item.barcodes],
		"suppliers": [{"supplier": s.supplier, "supplier_part_no": s.supplier_part_no} for s in item.supplier_items],
		"retail_price": _retail_price(item.item_code, price_list),
		"available_to_sell": _available(item.item_code),
		"tags": (item.get("_user_tags") or "").strip(","),
		"allow_add_product": allow_add_product(),
	}


@frappe.whitelist()
def get_product_page(item_code: str) -> dict:
	"""Everything the product page shows: the product, its stock per store and all its variants."""
	require_catalog()
	if not frappe.db.exists("Item", item_code):
		frappe.throw(_("Product {0} was not found.").format(frappe.bold(item_code)), frappe.DoesNotExistError)
	item = frappe.get_doc("Item", item_code)
	main = frappe.get_doc("Item", item.variant_of) if item.variant_of else item
	variants = _variants(main.name) if cint(main.has_variants) else []
	members = variants or [item]
	codes = [row.name for row in members]
	stores, stock = _stock_by_store(codes)
	options = _variant_options(codes) if variants else {}
	if variants:
		members.sort(key=lambda row: [option["order"] for option in options.get(row.name, [])])

	published = _published_item_codes()
	price_list = _selling_price_list()
	images = _images([*members, item])
	rows = [
		{
			"item_code": row.name,
			"item_name": row.item_name,
			"image": images[row.name],
			"options": [{"name": o["name"], "value": o["value"]} for o in options.get(row.name, [])],
			"retail_price": _retail_price(row.name, price_list),
			"available_to_sell": sum(stock[row.name].values()),
			"stock": [stock[row.name].get(store, 0) for store in stores],
			"disabled": cint(row.disabled),
		}
		for row in members
	]
	return {
		"item_code": item.name,
		"item_name": item.item_name,
		"main_name": main.item_name,
		"image": images[item.name] or next((row["image"] for row in rows if row["image"]), None),
		"description": _plain_text(item.description or main.description, (item.item_name, main.item_name, item.name)),
		"item_group": item.item_group,
		"brand": item.brand or main.brand,
		"barcodes": [row.barcode for row in item.barcodes],
		"suppliers": [
			{"supplier": row.supplier, "supplier_part_no": row.supplier_part_no}
			for row in (item.supplier_items or main.supplier_items)
		],
		"tags": [tag.strip() for tag in (item.get("_user_tags") or "").split(",") if tag.strip()],
		"channels": _channels(item, published),
		"created": str(item.creation)[:10],
		"disabled": cint(item.disabled),
		"has_variants": cint(item.has_variants),
		"stores": stores,
		"rows": rows,
		"is_family": bool(variants),
		"can_edit": can_edit_catalog(),
	}


def _variants(template: str) -> list[dict]:
	return frappe.get_all(
		"Item",
		filters={"variant_of": template},
		fields=["name", "item_name", "image", "variant_of", "disabled"],
		order_by="item_name asc, name asc",
		limit_page_length=0,
	)


def _variant_options(codes: list[str]) -> dict[str, list[dict]]:
	"""{variant: its options}, each with the place of its value in the option's own list (S, M, L)."""
	rows = frappe.get_all(
		"Item Variant Attribute",
		filters={"parent": ["in", codes], "parenttype": "Item"},
		fields=["parent", "attribute", "attribute_value"],
		order_by="parent, idx",
		limit_page_length=0,
	)
	places = {
		(value.parent, value.attribute_value): value.idx
		for value in frappe.get_all(
			"Item Attribute Value",
			filters={"parent": ["in", list({row.attribute for row in rows}) or [""]]},
			fields=["parent", "attribute_value", "idx"],
			limit_page_length=0,
		)
	}
	out = {}
	for row in rows:
		value = row.attribute_value or ""
		place = places.get((row.attribute, value))
		# Number options have no list of values, so they go by the number itself.
		order = (0, place, value) if place is not None else (1, flt(value), value)
		out.setdefault(row.parent, []).append({"name": row.attribute, "value": value, "order": order})
	return out


def _stock_by_store(codes: list[str]) -> tuple[list[str], dict[str, dict[str, float]]]:
	"""(columns, {item: {column: quantity}}). Stock outside the stores goes under Other locations."""
	stores = {}
	for outlet in frappe.get_all(
		"Store Outlets",
		filters={"warehouse": ["is", "set"]},
		fields=["name", "warehouse"],
		order_by="name",
		limit_page_length=0,
	):
		# Stores that share a warehouse share its stock: one column, so nothing is counted twice.
		stores.setdefault(outlet.warehouse, []).append(outlet.name)
	columns = [" / ".join(names) for names in stores.values()]
	other = _("Other locations")
	stock = {code: {} for code in codes}
	for row in frappe.get_all(
		"Bin",
		filters={"item_code": ["in", codes], "actual_qty": ["!=", 0]},
		fields=["item_code", "warehouse", "actual_qty"],
		limit_page_length=0,
	):
		column = " / ".join(stores[row.warehouse]) if row.warehouse in stores else other
		if column == other and other not in columns:
			columns.append(other)
		stock[row.item_code][column] = stock[row.item_code].get(column, 0) + flt(row.actual_qty)
	return columns, stock


def _plain_text(html: str | None, names) -> str:
	"""The description as text, or nothing when it only repeats the product's name."""
	text = re.sub(r"(?i)<br\s*/?>|</(p|div|li|h[1-6]|tr)>", "\n", html or "")
	text = unescape(strip_html(text)).replace("\xa0", " ")
	text = re.sub(r"\n\s*\n+", "\n\n", "\n".join(line.strip() for line in text.splitlines())).strip()
	return "" if text in {(name or "").strip() for name in names} else text


@frappe.whitelist(methods=["POST"])
def save_product(product=None) -> dict:
	"""Create or update an Item. Creating is blocked while allow_add_product is off."""
	require_catalog(write=True)
	data = parse_json(product, {}) or {}
	item_code = (data.get("item_code") or "").strip()
	creating = not item_code or not frappe.db.exists("Item", item_code)
	if creating and not allow_add_product():
		frappe.throw(
			_(
				"New products cannot be created in ERPNext yet. The previous till stays the product master until the cutover. A System Manager can turn on Allow Add Product in Retail Store Settings after that."
			),
			title=_("Add product is turned off"),
		)
	if creating:
		item = frappe.new_doc("Item")
		item.item_code = item_code or data.get("item_name")
		item.item_group = data.get("item_group") or frappe.db.get_value("Item Group", {"is_group": 0}, "name")
		item.stock_uom = data.get("stock_uom") or "Nos"
		item.is_stock_item = 1
		item.is_sales_item = 1
	else:
		item = frappe.get_doc("Item", item_code)

	item.item_name = data.get("item_name") or item.item_name
	if data.get("item_group"):
		item.item_group = data["item_group"]
	if "brand" in data:
		item.brand = data.get("brand")
	if "description" in data:
		item.description = data.get("description")
	if "disabled" in data:
		item.disabled = cint(data.get("disabled"))
	if "show_in_website" in data and item.meta.has_field("show_in_website"):
		item.show_in_website = cint(data.get("show_in_website"))
	item.save()

	if data.get("retail_price") not in (None, ""):
		_set_price(item.item_code, flt(data.get("retail_price")))
	if data.get("barcode"):
		_ensure_barcode(item, data.get("barcode"))
	if data.get("supplier"):
		_ensure_supplier(item, data.get("supplier"), data.get("supplier_part_no"))
	if data.get("tags") is not None:
		_set_tags(item.item_code, data.get("tags"))
	return get_product(item.item_code)


def _set_price(item_code, rate):
	price_list = _selling_price_list()
	if not price_list:
		return
	name = frappe.db.get_value("Item Price", {"item_code": item_code, "price_list": price_list, "selling": 1}, "name")
	if name:
		frappe.db.set_value("Item Price", name, "price_list_rate", rate)
	else:
		frappe.get_doc(
			{
				"doctype": "Item Price",
				"item_code": item_code,
				"price_list": price_list,
				"selling": 1,
				"price_list_rate": rate,
			}
		).insert()


def _ensure_barcode(item, barcode):
	barcode = (barcode or "").strip()
	if not barcode:
		return
	if any(row.barcode == barcode for row in item.barcodes):
		return
	item.append("barcodes", {"barcode": barcode})
	item.save()


def _ensure_supplier(item, supplier, supplier_part_no=None):
	if any(row.supplier == supplier for row in item.supplier_items):
		return
	item.append("supplier_items", {"supplier": supplier, "supplier_part_no": supplier_part_no})
	item.save()


def _set_tags(item_code, tags):
	from frappe.desk.doctype.tag.tag import add_tag

	wanted = {t.strip() for t in (tags or "").split(",") if t.strip()}
	for tag in wanted:
		add_tag(tag, "Item", item_code)


@frappe.whitelist(methods=["POST"])
def import_products(csv_text: str) -> dict:
	"""CSV columns: item_code, item_name, retail_price, barcode, brand, item_group, supplier.

	New item codes are refused while Allow Add Product is off. Existing items
	can still be updated (price, barcode, brand).
	"""
	require_catalog(write=True)
	reader = csv.DictReader(io.StringIO(csv_text or ""))
	created = updated = skipped = 0
	errors = []
	for i, row in enumerate(reader, start=2):
		try:
			code = (row.get("item_code") or row.get("sku") or "").strip()
			exists = bool(code and frappe.db.exists("Item", code))
			if not exists and not allow_add_product():
				skipped += 1
				errors.append(_("Row {0}: new product {1} skipped (Add product is off).").format(i, code or "?"))
				continue
			save_product(
				{
					"item_code": code,
					"item_name": row.get("item_name") or row.get("name") or code,
					"retail_price": row.get("retail_price") or row.get("price"),
					"barcode": row.get("barcode"),
					"brand": row.get("brand"),
					"item_group": row.get("item_group") or row.get("category"),
					"supplier": row.get("supplier"),
					"supplier_part_no": row.get("supplier_code"),
				}
			)
			if exists:
				updated += 1
			else:
				created += 1
		except Exception as e:
			errors.append(_("Row {0}: {1}").format(i, str(e)))
	return {"created": created, "updated": updated, "skipped": skipped, "errors": errors}


# --- related masters -------------------------------------------------------


@frappe.whitelist()
def list_promotions() -> dict:
	require_catalog()
	rules = frappe.get_all(
		"Pricing Rule",
		fields=["name", "title", "apply_on", "price_or_product_discount", "discount_percentage", "selling", "disable", "valid_from", "valid_upto"],
		order_by="modified desc",
		limit=100,
	)
	schemes = []
	if frappe.db.exists("DocType", "Promotional Scheme"):
		schemes = frappe.get_all(
			"Promotional Scheme",
			fields=["name", "apply_on", "selling", "disable", "valid_from", "valid_upto"],
			order_by="modified desc",
			limit=100,
		)
	coupons = []
	if frappe.db.exists("DocType", "Coupon Code"):
		coupons = frappe.get_all(
			"Coupon Code",
			fields=["name", "coupon_name", "coupon_code", "pricing_rule", "valid_from", "valid_upto", "used", "maximum_use"],
			order_by="modified desc",
			limit=100,
		)
	return {"pricing_rules": rules, "promotional_schemes": schemes, "coupons": coupons}


@frappe.whitelist(methods=["POST"])
def save_promotion(promotion=None) -> dict:
	require_catalog(write=True)
	data = parse_json(promotion, {}) or {}
	title = (data.get("title") or "").strip()
	if not title:
		frappe.throw(_("Enter a promotion name."))
	rule = frappe.new_doc("Pricing Rule")
	rule.title = title
	rule.apply_on = data.get("apply_on") or "Transaction"
	rule.price_or_product_discount = "Price"
	rule.rate_or_discount = "Discount Percentage"
	rule.discount_percentage = flt(data.get("discount_percentage"))
	rule.selling = 1
	rule.company = data.get("company") or frappe.db.get_single_value("Global Defaults", "default_company")
	if data.get("item_code"):
		rule.apply_on = "Item Code"
		rule.append("items", {"item_code": data["item_code"]})
	coupon_code = (data.get("coupon_code") or "").strip()
	# Without this, ERPNext gives the discount on every sale, code or not.
	rule.coupon_code_based = 1 if coupon_code else 0
	rule.insert()
	if coupon_code:
		coupon = frappe.new_doc("Coupon Code")
		coupon.coupon_name = title
		coupon.coupon_code = coupon_code
		coupon.pricing_rule = rule.name
		coupon.coupon_type = "Promotional"
		coupon.insert()
	return list_promotions()


@frappe.whitelist()
def list_price_books() -> list[dict]:
	require_catalog()
	return frappe.get_all(
		"Price List",
		fields=["name", "price_list_name", "currency", "selling", "buying", "enabled"],
		order_by="name",
	)


@frappe.whitelist(methods=["POST"])
def save_price_book(price_book=None) -> dict:
	require_catalog(write=True)
	data = parse_json(price_book, {}) or {}
	name = (data.get("price_list_name") or data.get("name") or "").strip()
	if not name:
		frappe.throw(_("Enter a price book name."))
	if frappe.db.exists("Price List", name):
		doc = frappe.get_doc("Price List", name)
	else:
		doc = frappe.new_doc("Price List")
		doc.price_list_name = name
	doc.currency = data.get("currency") or "CAD"
	doc.selling = cint(data.get("selling", 1))
	doc.buying = cint(data.get("buying", 0))
	doc.enabled = cint(data.get("enabled", 1))
	doc.save()
	return {"name": doc.name}


@frappe.whitelist()
def list_price_book_items(price_list: str) -> list[dict]:
	require_catalog()
	return frappe.get_all(
		"Item Price",
		filters={"price_list": price_list},
		fields=["name", "item_code", "item_name", "price_list_rate", "currency"],
		order_by="item_code",
		limit=500,
	)


@frappe.whitelist()
def list_brands() -> list[dict]:
	require_catalog()
	rows = frappe.get_all("Brand", fields=["name", "brand", "description"], order_by="name")
	for row in rows:
		row["product_count"] = frappe.db.count("Item", {"brand": row.name})
	return rows


@frappe.whitelist(methods=["POST"])
def save_brand(brand=None) -> dict:
	require_catalog(write=True)
	data = parse_json(brand, {}) or {}
	name = (data.get("brand") or data.get("name") or "").strip()
	if not name:
		frappe.throw(_("Enter a brand name."))
	if frappe.db.exists("Brand", name):
		doc = frappe.get_doc("Brand", name)
	else:
		doc = frappe.new_doc("Brand")
		doc.brand = name
	doc.description = data.get("description")
	doc.save()
	return {"name": doc.name}


@frappe.whitelist()
def list_suppliers() -> list[dict]:
	require_catalog()
	rows = frappe.get_all(
		"Supplier",
		fields=["name", "supplier_name", "supplier_group", "disabled"],
		order_by="supplier_name",
		limit=500,
	)
	for row in rows:
		row["product_count"] = frappe.db.count("Item Supplier", {"supplier": row.name})
		row["description"] = frappe.db.get_value("Supplier", row.name, "supplier_details") if frappe.get_meta("Supplier").has_field("supplier_details") else ""
	return rows


@frappe.whitelist(methods=["POST"])
def save_supplier(supplier=None) -> dict:
	require_catalog(write=True)
	data = parse_json(supplier, {}) or {}
	name = (data.get("supplier_name") or "").strip()
	if not name:
		frappe.throw(_("Enter a supplier name."))
	if data.get("name") and frappe.db.exists("Supplier", data["name"]):
		doc = frappe.get_doc("Supplier", data["name"])
	else:
		doc = frappe.new_doc("Supplier")
		doc.supplier_group = data.get("supplier_group") or frappe.db.get_value(
			"Supplier Group", {"is_group": 0}, "name"
		)
		doc.supplier_type = "Company"
	doc.supplier_name = name
	doc.save()
	return {"name": doc.name}


@frappe.whitelist()
def list_categories() -> list[dict]:
	require_catalog()
	rows = frappe.get_all(
		"Item Group",
		fields=["name", "item_group_name", "parent_item_group", "is_group"],
		order_by="lft",
	)
	for row in rows:
		row["product_count"] = frappe.db.count("Item", {"item_group": row.name})
	return rows


@frappe.whitelist(methods=["POST"])
def save_category(category=None) -> dict:
	require_catalog(write=True)
	data = parse_json(category, {}) or {}
	name = (data.get("item_group_name") or "").strip()
	if not name:
		frappe.throw(_("Enter a category name."))
	if frappe.db.exists("Item Group", name):
		doc = frappe.get_doc("Item Group", name)
	else:
		doc = frappe.new_doc("Item Group")
		doc.item_group_name = name
		doc.parent_item_group = data.get("parent_item_group") or "All Item Groups"
	doc.is_group = cint(data.get("is_group"))
	doc.save()
	return {"name": doc.name}


@frappe.whitelist()
def list_tags() -> list[dict]:
	require_catalog()
	tags = _all_tags()
	out = []
	for tag in tags:
		count = frappe.db.count("Item", {"_user_tags": ["like", f"%{tag}%"]})
		out.append({"name": tag, "item_count": count})
	return out


@frappe.whitelist(methods=["POST"])
def save_tag(tag: str) -> dict:
	require_catalog(write=True)
	tag = (tag or "").strip()
	if not tag:
		frappe.throw(_("Enter a tag."))
	if frappe.db.exists("DocType", "Tag") and not frappe.db.exists("Tag", tag):
		frappe.get_doc({"doctype": "Tag", "name": tag}).insert(ignore_permissions=True)
	return {"name": tag}
