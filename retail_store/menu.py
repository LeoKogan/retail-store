"""One menu for the web pages of the retail apps, with only what the person's roles open.

A page shows it when its context has `retail_menu_page` set, or when it uses the
"Employee Side Bar" (the staff Web Pages, the time off form and the label page).
It is drawn by templates/includes/web_sidebar.html.

Other apps add their own entries with a hook. The function takes no arguments and
returns the entries for the logged-in person:

	retail_menu_items = ["my_app.menu.get_menu_items"]

An entry has a `section`, a `title` and a `route`. `hint` also puts it on /staff, as a
card, and `also` lists other routes that belong to it. The menu only hides links: every
page still has to check who opens it.
"""

import frappe

from retail_store.staff import MANAGER_ROLES, can_count, has_any_role, is_staff

SIDEBAR = "Employee Side Bar"
# Sections in the order they are shown. Any others come after these.
SECTIONS = ("Staff", "Point of Sale", "Catalog", "Receive Stock", "Store", "Consignment", "Manage")

# The roles that /manage-shifts opens for editing.
SCHEDULE_MANAGER_ROLES = {"System Manager", "Store Manager", "Sales Store Manager"}

# The first match is the one shown.
ROLE_LABELS = (
	("Admin", {"System Manager"}),
	("Manager", {"Store Manager", "Sales Store Manager", "Sales Manager"}),
	("Consignor Manager", {"Consignor Manager"}),
	("HR", {"HR Manager", "HR User"}),
	("Associate", {"Sales Associate", "Store Associate"}),
)


def update_website_context(context):
	"""Hook: put the menu on the pages that ask for it."""
	if not (context.get("retail_menu_page") or context.get("website_sidebar") == SIDEBAR):
		return
	menu = get_menu()
	if menu:
		for section in menu["sections"]:
			for row in section["items"]:
				if section["title"] == "Point of Sale" and row["title"] == "Sell" and row["route"] == "/register?view=sell":
					try:
						from retail_store.pos.opening_status import menu_register_is_open

						row["register_status"] = "open" if menu_register_is_open() else "closed"
					except Exception:
						frappe.log_error(title="Staff menu register status failed", message=frappe.get_traceback())
						row["register_status"] = "closed"
	# The menu is personal, so the page must never come from the shared page cache.
	return {"retail_menu": menu, "show_sidebar": 1 if menu else 0, "no_cache": 1}


def get_menu():
	"""The menu of the logged-in person, or None if there is nothing to show."""
	if frappe.session.user == "Guest":
		return None

	items = get_menu_items()
	for method in frappe.get_hooks("retail_menu_items"):
		items += frappe.get_attr(method)() or []
	if not items:
		return None

	path = frappe.request.path.strip("/") if getattr(frappe, "request", None) else ""
	current = None
	sections = {}
	for item in items:
		item["active"] = _is_current(item, path)
		if item["active"]:
			current = item["title"]
		sections.setdefault(item["section"], []).append(item)

	order = [s for s in SECTIONS if s in sections] + [s for s in sections if s not in SECTIONS]
	query = ""
	request = getattr(frappe, "request", None)
	raw_query = getattr(request, "query_string", "") if request else ""
	if isinstance(raw_query, bytes):
		query = raw_query.decode()
	else:
		query = str(raw_query or "")
	# A hidden Price books link opens the default Products view.
	if path == "catalog":
		from urllib.parse import parse_qs

		from retail_store.catalog_features import SHOW_PRICE_BOOKS

		if not SHOW_PRICE_BOOKS and parse_qs(query).get("page") == ["pricebooks"]:
			query = "page=products"

	# One delivery, and /receiving without a list, belong to the expected deliveries.
	if path == "receiving" and not any(part in query for part in ("new=1", "tab=")):
		query = "tab=orders"

	built = []
	for title in order:
		rows = sections[title]
		for row in rows:
			row["icon"] = _icon(row["title"])
			if "?" in row["route"]:
				route_path, route_query = row["route"].split("?", 1)
				row["active"] = path == route_path.strip("/") and route_query in query
			elif row["route"] in ("/register", "/catalog"):
				row["active"] = path == row["route"].strip("/")
		built.append({
			"title": title,
			"items": rows,
			"icon": _icon(title),
			"open": any(row.get("active") for row in rows),
		})
	return {
		"sections": built,
		"current": current,
		"show_desk": is_staff() and _is_desk_user(),
		"role": get_role_label(),
	}


def get_menu_items():
	"""The entries of this app: staff pages, the till, labels and the managers' lists."""
	if not is_staff():
		return []

	def item(section, title, route, hint=None, also=()):
		return {"section": section, "title": title, "route": route, "hint": hint, "also": also}

	plans_shifts = has_any_role(SCHEDULE_MANAGER_ROLES)
	items = [
		item("Staff", "Staff Home", "/staff"),
		item("Staff", "Clock In/Out", "/clock", "Start or end your shift"),
		item(
			"Staff",
			"Manage Shifts" if plans_shifts else "My Shifts",
			"/manage-shifts",
			"Plan the schedule" if plans_shifts else "Your schedule",
			also=("/my-shifts",),
		),
		item("Staff", "My Tasks", "/my-tasks", "What to do today"),
		item(
			"Staff",
			"My Time Off Requests",
			"/clock#time-off",
			"View or request time off",
			also=("/block-time-off",),
		),
		item("Staff", "Sales Goals", "/sales-goals", "Targets and commissions"),
		item("Staff", "My Notifications", "/my-notifications", "Choose your email and text reports"),
	]

	if _can_open_till():
		items.append(item("Point of Sale", "Sell", "/register?view=sell", "Sell in the browser"))
		items.append(item("Point of Sale", "Open/Close", "/register?view=open"))
		items.append(item("Point of Sale", "Sales history", "/register?view=history"))
		items.append(item("Point of Sale", "Cash management", "/register?view=cash", also=("/cash-management",)))
		items.append(item("Point of Sale", "Customer display", "/register-display"))
		items[-1]["blank"] = 1
		items.append(item("Catalog", "Catalog", "/catalog?page=products", "Products, promotions and gift cards"))
		items.append(item("Catalog", "Customers", "/customers", "Look up a customer"))
		items.append(item("Catalog", "Promotions", "/catalog?page=promotions"))
		from retail_store.catalog_features import SHOW_PRICE_BOOKS

		if SHOW_PRICE_BOOKS:
			items.append(item("Catalog", "Price books", "/catalog?page=pricebooks"))
		items.append(item("Catalog", "Brands", "/catalog?page=brands"))
		items.append(item("Catalog", "Suppliers", "/catalog?page=suppliers"))
		items.append(item("Catalog", "Gift cards", "/catalog?page=giftcards"))
	if can_count():
		items.append(item("Receive Stock", "New delivery", "/receiving?new=1"))
		items.append(item("Receive Stock", "Expected deliveries", "/receiving?tab=orders", "Receive what suppliers deliver"))
		items.append(item("Receive Stock", "Saved deliveries", "/receiving?tab=draft"))
		items.append(item("Receive Stock", "Received deliveries", "/receiving?tab=received"))
		items.append(item("Store", "Inventory Counts", "/inventory-count", "Count a store's stock"))
	labels = _get_labels_route()
	if labels:
		items.append(item("Store", "Labels", labels, "Print product labels"))

	# These open in the Desk, so they need a Desk login and the rights in Role Permissions Manager.
	if _is_desk_user() and has_any_role(MANAGER_ROLES):
		for title, doctype, right, hint in (
			("Employees", "Employee", "read", "Staff records"),
			("Timesheets", "Store Timesheets", "write", "Check and approve hours"),
			("Time Off Requests", "Leave Application", "submit", "Approve days off"),
			("Stores", "Store Outlets", "write", "Hours, goals and stock location"),
			("Notification Settings", "Staff Notification Type", "write", "Who may receive each report"),
			("Staff Subscriptions", "Staff Notification Subscription", "write", "Staff notification choices"),
		):
			if frappe.has_permission(doctype, right):
				items.append(item("Manage", title, f"/desk/{frappe.scrub(doctype).replace('_', '-')}", hint))
	return items


def get_role_label():
	for label, roles in ROLE_LABELS:
		if has_any_role(roles):
			return label
	return "Staff" if is_staff() else None


def _is_desk_user():
	return frappe.db.get_value("User", frappe.session.user, "user_type") == "System User"


def _can_open_till():
	# Not the rights on the Desk page Point of Sale: store staff no longer have those.
	return _is_desk_user() and bool(frappe.has_permission("Sales Invoice", "create"))


def _get_labels_route():
	if frappe.db.exists("Web Page", {"route": "labels", "published": 1}):
		return "/labels"
	# Retail Labels was called label_creator before.
	if {"retail_labels", "label_creator"}.intersection(frappe.get_installed_apps()):
		return "/label-creator"


def _is_current(item, path):
	routes = [route.strip("/") for route in (item["route"], *(item.get("also") or ()))]
	return any(path == route or path.startswith(route + "/") for route in routes)


def _icon(name):
	paths = {
		"Staff": '<path d="M4 11l8-7 8 7v9H4z"/>',
		"Staff Home": '<path d="M4 11l8-7 8 7v9H4z"/>',
		"Point of Sale": '<path d="M3 4h2l2.4 11h10.2L20 7H7"/><circle cx="9" cy="19" r="1.4"/><circle cx="17" cy="19" r="1.4"/>',
		"Sell": '<path d="M3 4h2l2.4 11h10.2L20 7H7"/><circle cx="9" cy="19" r="1.4"/><circle cx="17" cy="19" r="1.4"/>',
		"Open/Close": '<rect x="4" y="10" width="16" height="10" rx="2"/><path d="M8 10V7a4 4 0 018 0v3"/>',
		"Sales history": '<path d="M4 12a8 8 0 108-8"/><path d="M4 5v7h7"/>',
		"Cash management": '<rect x="3" y="6" width="18" height="12" rx="2"/><circle cx="12" cy="12" r="2.5"/>',
		"Customer display": '<rect x="3" y="5" width="18" height="12" rx="2"/><path d="M8 21h8M12 17v4"/>',
		"Store": '<path d="M4 9l1.5-5h13L20 9M5 9v11h14V9M4 9h16M10 20v-6h4v6"/>',
		"Receive Stock": '<path d="M12 3v10M8 9l4 4 4-4"/><path d="M4 13v7h16v-7"/>',
		"New delivery": '<path d="M12 5v14M5 12h14"/>',
		"Expected deliveries": '<circle cx="12" cy="12" r="8"/><path d="M12 7v5l3 2"/>',
		"Saved deliveries": '<path d="M4 20h4L19 9l-4-4L4 16z"/>',
		"Received deliveries": '<path d="M5 12l5 5 9-10"/>',
		"Inventory Counts": '<rect x="5" y="5" width="14" height="16" rx="2"/><path d="M9 5V3h6v2M9 13l2 2 4-4"/>',
		"Catalog": '<path d="M4 8l8-4 8 4-8 4-8-4z"/><path d="M4 8v8l8 4 8-4V8"/>',
	}
	body = paths.get(name, '<circle cx="12" cy="8" r="3.5"/><path d="M5 20c1.5-4 12.5-4 14 0"/>')
	return '<svg class="rs-acc-icon" viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">' + body + '</svg>'
