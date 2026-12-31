import frappe

from retail_store.shop_front import can_buy, get_new_arrivals, get_stores, is_enabled

sitemap = 1


def get_context(context):
	if not is_enabled():
		raise frappe.PageDoesNotExistError
	front = frappe.get_cached_doc("Shop Front")
	context.front = front
	context.title = frappe.db.get_single_value("Website Settings", "app_name") or front.hero_heading or "Shop"
	context.full_width = 1
	context.no_breadcrumbs = 1
	# Prices and products change without this page being saved.
	context.no_cache = 1
	context.arrivals = get_new_arrivals(front.arrivals_count)
	context.can_buy = can_buy()
	context.stores = get_stores(front.stores) if front.show_stores else []
