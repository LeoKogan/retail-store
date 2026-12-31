"""Public shop home for guests, shopper Desk lock-out, and a shopping-only portal sidebar."""

import frappe

# Shopping pages a Website User keeps. The sidebar template adds My Account (/me).
SHOPPER_ROUTES = {
	"/orders": 1,
}

PROFILE_ROUTES = {"/me", "/profile", "/update-profile"}

DESK_PREFIXES = ("/desk", "/app")


def _route(item) -> str:
	route = (item.get("route") or "") if hasattr(item, "get") else ""
	if not route:
		return ""
	route = route.split("?")[0].split("#")[0]
	return "/" + route.strip("/") if route.strip("/") else "/"


def _is_consignor_route(route: str) -> bool:
	return route == "/consignor" or route.startswith("/consignor/") or route.startswith("/consignor-") or route.startswith("/consignor_")


def is_website_user(user: str | None = None) -> bool:
	user = user or getattr(getattr(frappe.local, "session", None), "user", None)
	if not user or user in ("Guest", "Administrator"):
		return False
	return frappe.db.get_value("User", user, "user_type") == "Website User"


def shopper_home() -> str:
	if frappe.db.exists("DocType", "Shop Front"):
		from retail_store.shop_front import is_enabled

		if is_enabled():
			return "/shop"
	return "/orders"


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
	if is_website_user():
		context["is_portal_user"] = True
		context["disable_signup"] = True if _signup_disabled() else context.get("disable_signup")
	items = context.get("sidebar_items")
	if not items:
		return
	path = getattr(getattr(frappe.local, "request", None), "path", "") or ""
	# The consignor portal has its own navigation.
	if _is_consignor_route("/" + path.strip("/")):
		return
	context["sidebar_items"] = filter_sidebar(items)


def _signup_disabled() -> bool:
	try:
		from frappe.website.utils import is_signup_disabled

		return bool(is_signup_disabled())
	except Exception:
		return bool(frappe.db.get_single_value("Website Settings", "disable_signup"))


def signup_disabled() -> bool:
	return _signup_disabled()


def set_guest_home():
	"""before_request: guests see the shop at /, Website Users never open Desk."""
	request = getattr(frappe.local, "request", None)
	if not request or getattr(frappe.local, "session", None) is None:
		return
	path = request.path or ""
	if is_website_user() and request.method in ("GET", "HEAD"):
		if path == "/login" or any(path == p or path.startswith(p + "/") for p in DESK_PREFIXES):
			frappe.local.flags.redirect_location = shopper_home()
			raise frappe.Redirect
		if path in ("/", "/index", "/index.html"):
			frappe.local.flags.redirect_location = shopper_home()
			raise frappe.Redirect
	if frappe.session.user != "Guest" or request.method not in ("GET", "HEAD"):
		return
	if path not in ("/", "/index", "/index.html"):
		return
	if not frappe.db.exists("DocType", "Shop Front"):
		return
	from retail_store.shop_front import is_enabled

	if is_enabled():
		frappe.local.flags.home_page = "shop"


def on_session_creation(login_manager=None):
	"""Send Website Users to the shop after login, never to Desk."""
	user = frappe.session.user
	if not is_website_user(user):
		return
	from retail_store.webshop.permissions import ensure_shopper_link

	try:
		ensure_shopper_link(user)
	except Exception:
		frappe.log_error(title="Shopper portal link")
	home = shopper_home()
	if getattr(frappe.local, "response", None) is not None:
		frappe.local.response["home_page"] = home
	frappe.local.flags.home_page = home.lstrip("/")
