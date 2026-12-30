"""The public shop: a home page at /shop and one design for the public pages.

What it says comes from the Shop Front settings, the menu and footer from Website
Settings, stores and hours from Store Outlets, and products from the Webshop app, which
is optional. Nothing about a particular business belongs in this file.
"""

import frappe
from frappe.utils import cint, get_time

DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


def is_enabled():
	return bool(cint(frappe.db.get_single_value("Shop Front", "enabled")))


def update_website_context(context):
	"""Hook: the design and announcement bar, on public pages only.

	Staff and consignor pages have their own menu and keep the site's plain theme.
	"""
	if context.get("retail_menu_page") or context.get("website_sidebar") or context.get("show_sidebar"):
		return
	if not is_enabled():
		return
	values = {"body_class": f"{context.get('body_class') or ''} rs-shop".strip()}
	announcement = frappe.db.get_single_value("Shop Front", "announcement")
	if announcement:
		bar = f'<div class="rs-shop-bar">{frappe.utils.escape_html(announcement)}</div>'
		values["banner_html"] = bar + (context.get("banner_html") or "")
	return values


def get_new_arrivals(count):
	"""The products published last, with a price only where the shop's settings show one."""
	if not cint(count) or "webshop" not in frappe.get_installed_apps():
		return []
	from webshop.webshop.shopping_cart.product_info import get_product_info_for_website

	items = frappe.get_all(
		"Website Item",
		filters={"published": 1, "variant_of": ("is", "not set")},
		fields=["item_code", "web_item_name", "route", "website_image", "has_variants"],
		order_by="creation desc",
		limit=min(cint(count), 40),
	)
	for item in items:
		info = get_product_info_for_website(item.item_code, skip_quotation_creation=True)
		price = (info.get("product_info") or {}).get("price") or {}
		item.price = price.get("formatted_price_sales_uom") or price.get("formatted_price")
	return items


def get_stores():
	"""Open stores with their hours. Goals and other internal fields are never read out."""
	stores = []
	for name in frappe.get_all("Store Outlets", filters={"status": "Open"}, order_by="outlet_name", pluck="name"):
		doc = frappe.get_cached_doc("Store Outlets", name)
		address = None
		if doc.outlet_address:
			address = frappe.db.get_value(
				"Address", doc.outlet_address, ["address_line1", "address_line2", "city", "phone"], as_dict=True
			)
		stores.append(
			{
				"name": doc.outlet_name,
				"address": address,
				"hours": group_hours(doc.outlet_hours_and_target_sales or doc.outlet_hours),
			}
		)
	return stores


def group_hours(rows):
	"""Join days in a row with the same hours: [("Thursday to Sunday", "9am to 5pm")]."""
	by_day = {row.dayoftheweek: _hours_text(row) for row in rows or []}
	groups = []
	for index, day in enumerate(DAYS):
		text = by_day.get(day)
		if not text:
			continue
		if groups and groups[-1]["text"] == text and groups[-1]["last"] == index - 1:
			groups[-1]["last"] = index
		else:
			groups.append({"first": index, "last": index, "text": text})
	return [
		(DAYS[g["first"]] if g["first"] == g["last"] else f"{DAYS[g['first']]} to {DAYS[g['last']]}", g["text"])
		for g in groups
	]


def _hours_text(row):
	if row.open_or_close == "Closed":
		return "Closed"
	if row.open_time is None or row.close_time is None:
		return None
	return f"{_clock(row.open_time)} to {_clock(row.close_time)}"


def _clock(value):
	time = get_time(value)
	minutes = f":{time.minute:02d}" if time.minute else ""
	return f"{time.hour % 12 or 12}{minutes}{'am' if time.hour < 12 else 'pm'}"
