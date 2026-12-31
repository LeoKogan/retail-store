"""The public shop: a home page at /shop and one design for the public pages.

What it says comes from the Shop Front settings, the menu and footer from Website
Settings, stores and hours from Store Outlets, and products from the Webshop app, which
is optional. Nothing about a particular business belongs in this app: a store's texts,
pictures, colours and fonts are settings, so an update of the app never overwrites them.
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
	values = {
		"body_class": " ".join([*filter(None, [context.get("body_class")]), *get_classes(front)]),
		"banner_html": get_style(front) + get_announcement(front) + (context.get("banner_html") or ""),
	}
	if front.logo:
		name = frappe.utils.escape_html(frappe.db.get_single_value("Website Settings", "app_name") or "")
		values["brand_html"] = f'<img src="{frappe.utils.escape_html(front.logo)}" alt="{name}">'
	return values


def get_classes(front):
	classes = ["rs-shop"]
	if cint(front.menu_on_picture):
		classes.append("rs-shop-menu-on-picture")
	if front.hero_align == "Center":
		classes.append("rs-shop-centered")
	if front.corners == "Rounded":
		classes.append("rs-shop-rounded")
	if cint(front.large_first_categories):
		classes.append("rs-shop-large-first")
	return classes


def get_style(front):
	"""The colours, fonts and columns of the settings, as the variables of shop_front.css.

	Shop Front checks these values when it is saved, so that they can't end the style.
	"""
	rules = {
		"page": front.page_color,
		"ink": front.text_color,
		"bar": front.bar_color,
		"on-bar": front.bar_text_color or readable_on(front.bar_color),
		"header": front.header_color,
		"on-header": front.header_text_color or readable_on(front.header_color),
		"category-columns": cint(front.category_columns),
		"product-columns": cint(front.product_columns),
	}
	faces = ""
	for field, name in (("heading_font", "heading-font"), ("body_font", "font")):
		font = front.get(field)
		if not font:
			continue
		rules[name] = f'"{font}", var(--font-stack)'
		file = front.get(f"{field}_file")
		if file:
			faces += f'@font-face{{font-family:"{font}";src:url("{file}");font-display:swap;}}'
	css = "".join(f"--rs-shop-{name}:{value};" for name, value in rules.items() if value)
	return f"<style>{faces}body.rs-shop{{{css}}}{front.custom_css or ''}</style>"


def readable_on(color):
	"""Black or white, whichever has more contrast on the colour."""
	if not color:
		return None
	digits = color.lstrip("#")
	if len(digits) == 3:
		digits = "".join(digit * 2 for digit in digits)
	channels = [int(digits[i : i + 2], 16) / 255 for i in (0, 2, 4)]
	channels = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
	light = 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2]
	return "#000000" if light > 0.179 else "#ffffff"


def _announcement_text(front):
	"""Keep the saved announcement, but drop delivery or shipping claims that settings turn off."""
	text = front.announcement or ""
	if not text:
		return ""
	lower = text.lower()
	mentions_delivery = "delivery" in lower
	mentions_shipping = "shipping" in lower
	if not mentions_delivery and not mentions_shipping:
		return text
	try:
		local_on = bool(cint(frappe.db.get_single_value("Retail Store Settings", "enable_local_delivery")))
		national_on = bool(cint(frappe.db.get_single_value("Retail Store Settings", "enable_national_shipping")))
		if not national_on:
			from retail_store.webshop.checkout import _distance_shipping_enabled

			national_on = _distance_shipping_enabled()
	except Exception:
		return text
	if (not mentions_delivery or local_on) and (not mentions_shipping or national_on):
		return text
	from retail_store.webshop.checkout import fulfillment_banner

	return fulfillment_banner()


def get_announcement(front):
	text = _announcement_text(front)
	if not text:
		return ""
	escape = frappe.utils.escape_html
	button = ""
	if front.announcement_button_label and front.announcement_button_link:
		button = f' <a href="{escape(front.announcement_button_link)}">{escape(front.announcement_button_label)}</a>'
	return f'<div class="rs-shop-bar">{escape(text)}{button}</div>'


def get_new_arrivals(count):
	"""The products published last, with a price only where the shop's settings show one."""
	if not cint(count) or "webshop" not in frappe.get_installed_apps():
		return []
	filters = {"published": 1, "variant_of": ("is", "not set")}
	if frappe.get_meta("Website Item").has_field("hide_from_catalog"):
		# The $1 checkout test item is reachable by link only.
		filters["hide_from_catalog"] = 0
	items = frappe.get_all(
		"Website Item",
		filters=filters,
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
				"name": (details[name].heading if name in details else None) or doc.outlet_name,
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
	if row.open_time == row.close_time:
		return "Closed"
	return f"{_clock(row.open_time)} to {_clock(row.close_time)}"


def _clock(value):
	time = get_time(value)
	minutes = f":{time.minute:02d}" if time.minute else ""
	return f"{time.hour % 12 or 12}{minutes}{'am' if time.hour < 12 else 'pm'}"
