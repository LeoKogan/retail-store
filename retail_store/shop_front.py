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
	front = frappe.get_cached_doc("Shop Front")
	classes = [context.get("body_class"), "rs-shop"]
	if front.fonts == "Syne and Didact Gothic":
		classes.append("rs-shop-syne")
	return {
		"body_class": " ".join(filter(None, classes)),
		"banner_html": get_colors(front) + get_announcement(front) + (context.get("banner_html") or ""),
	}


def get_colors(front):
	"""The colours chosen in the settings. Shop Front only saves them as #rrggbb."""
	rules = "".join(
		f"--rs-shop-{name}:{front.get(field)};"
		for name, field in (
			("page", "page_color"),
			("ink", "text_color"),
			("bar", "bar_color"),
			("dark", "header_color"),
		)
		if front.get(field)
	)
	return f"<style>body.rs-shop{{{rules}}}</style>" if rules else ""


def get_announcement(front):
	if not front.announcement:
		return ""
	escape = frappe.utils.escape_html
	button = ""
	if front.announcement_button_label and front.announcement_button_link:
		button = f' <a href="{escape(front.announcement_button_link)}">{escape(front.announcement_button_label)}</a>'
	return f'<div class="rs-shop-bar">{escape(front.announcement)}{button}</div>'


def get_new_arrivals(count):
	"""The products published last, with a price only where the shop's settings show one."""
	if not cint(count) or "webshop" not in frappe.get_installed_apps():
		return []
	items = frappe.get_all(
		"Website Item",
		filters={"published": 1, "variant_of": ("is", "not set")},
		fields=["item_code", "web_item_name", "route", "website_image", "has_variants"],
		order_by="creation desc",
		limit=min(cint(count), 40),
	)
	for item in items:
		price = get_shop_price(item.item_code) or {}
		item.price = price.get("formatted_price_sales_uom") or price.get("formatted_price")
	return items


def get_shop_price(item_code):
	settings = frappe.get_cached_doc("Webshop Settings")
	if not (cint(settings.enabled) and cint(settings.show_price)):
		return None
	if frappe.session.user != "Guest":
		from webshop.webshop.shopping_cart.product_info import get_product_info_for_website

		info = get_product_info_for_website(item_code, skip_quotation_creation=True)
		return (info.get("product_info") or {}).get("price")
	if cint(settings.hide_price_for_guest):
		return None
	# The Webshop app's own helper adds a customer called Guest when a visitor has none.
	# Opening the home page must not write anything, so ask ERPNext for the price directly.
	from erpnext.utilities.product import get_price

	return get_price(item_code, settings.price_list, settings.default_customer_group, settings.company)


def can_buy():
	"""Whether the Webshop app's cart is on."""
	return "webshop" in frappe.get_installed_apps() and bool(
		cint(frappe.db.get_single_value("Webshop Settings", "enabled"))
	)


def get_stores(details=()):
	"""Open stores with their hours. Goals and other internal fields are never read out.

	`details` are the Store Details rows of Shop Front. They choose the stores and their order.
	"""
	stores = []
	open_stores = frappe.get_all("Store Outlets", filters={"status": "Open"}, order_by="outlet_name", pluck="name")
	details = {row.outlet: row for row in details}
	for name in details or open_stores:
		if name not in open_stores:
			continue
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
				"details": details.get(name) or {},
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
