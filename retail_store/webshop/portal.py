"""Public shop home for guests and a shopping-only portal sidebar for Website Users."""

import frappe

# Shopping pages a Website User keeps. The sidebar template adds My Account (/me).
SHOPPER_ROUTES = {
	"/orders": 1,
	"/invoices": 2,
	"/shipments": 3,
	"/addresses": 4,
}

PROFILE_ROUTES = {"/me", "/profile", "/update-profile"}


def _route(item) -> str:
	route = (item.get("route") or "") if hasattr(item, "get") else ""
	if not route:
		return ""
	route = route.split("?")[0].split("#")[0]
	return "/" + route.strip("/") if route.strip("/") else "/"


def _is_consignor_route(route: str) -> bool:
	return route == "/consignor" or route.startswith("/consignor/") or route.startswith("/consignor-") or route.startswith("/consignor_")


def filter_sidebar(items, user: str | None = None):
	user = user or frappe.session.user
	if not items or user in ("Guest", "Administrator"):
		return items
	if frappe.db.get_value("User", user, "user_type") != "Website User":
		return items
	kept = []
	for item in items:
		if not hasattr(item, "get"):
			continue
		if item.get("group_title"):
			children = [
				c for c in (item.get("group_items") or [])
				if _route(c) in SHOPPER_ROUTES or _route(c) in PROFILE_ROUTES or _is_consignor_route(_route(c))
			]
			if children:
				group = dict(item)
				group["group_items"] = children
				kept.append(group)
			continue
		route = _route(item)
		if route in SHOPPER_ROUTES or route in PROFILE_ROUTES or _is_consignor_route(route):
			kept.append(item)
	return kept


def update_website_context(context):
	items = context.get("sidebar_items")
	if not items:
		return
	path = getattr(getattr(frappe.local, "request", None), "path", "") or ""
	# The consignor portal has its own navigation.
	if _is_consignor_route("/" + path.strip("/")):
		return
	context["sidebar_items"] = filter_sidebar(items)


def set_guest_home():
	"""before_request: the site root shows the shop home to guests."""
	request = getattr(frappe.local, "request", None)
	if not request or getattr(frappe.local, "session", None) is None:
		return
	if frappe.session.user != "Guest" or request.method not in ("GET", "HEAD"):
		return
	if request.path not in ("/", "/index", "/index.html"):
		return
	if not frappe.db.exists("DocType", "Shop Front"):
		return
	from retail_store.shop_front import is_enabled

	if is_enabled():
		frappe.local.flags.home_page = "shop"
