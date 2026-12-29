# Employee website landing page.
from html import escape

import frappe

from retail_store.staff import has_any_role, is_staff

# The roles that /manage-shifts opens for editing.
SCHEDULE_MANAGER_ROLES = {"System Manager", "Store Manager", "Sales Store Manager"}

# Title, route, short hint
STAFF_CARDS = [
	("Clock In/Out", "/clock", "Start or end your shift"),
	("My Shifts", "/manage-shifts", "Your schedule"),
	("My Tasks", "/my-tasks", "What to do today"),
	("Block Time Off", "/block-time-off", "Ask for days off"),
	("Sales Goals", "/sales-goals", "Targets and commissions"),
	("Point of Sale", "/register", "Open the till"),
	("Catalog", "/catalog", "Products, promotions, gift cards"),
	("My Account", "/me", "Profile and password"),
]


def get_context(context):
	user = frappe.session.user
	if user == "Guest":
		frappe.local.flags.redirect_location = "/login?redirect-to=/staff"
		raise frappe.Redirect

	roles = set(frappe.get_roles(user))
	if not is_staff(user):
		raise frappe.PermissionError(frappe._("The staff portal is only available to staff."))

	context.no_cache = 1
	context.show_sidebar = True
	context.website_sidebar = "Employee Side Bar"

	cards = list(STAFF_CARDS)
	if has_any_role(SCHEDULE_MANAGER_ROLES, user):
		cards = [
			("Manage Shifts", r, "Plan the schedule") if r == "/manage-shifts" else (t, r, h)
			for (t, r, h) in cards
		]

	# Only show POS link if user can create Sales Invoice
	if not frappe.has_permission("Sales Invoice", "create"):
		cards = [(t, r, h) for (t, r, h) in cards if r != "/app/point-of-sale"]

	if frappe.db.exists("Web Page", {"route": "labels", "published": 1}):
		cards.insert(-1, ("Labels", "/labels", "Print product labels"))
	elif frappe.db.exists("Web Page", {"route": "label-creator", "published": 1}):
		cards.insert(-1, ("Labels", "/label-creator", "Print product labels"))

	context.title = "Staff portal"
	company = frappe.db.get_default("company")
	context.brand_html = "<span>Home</span>"
	context.first_name = frappe.db.get_value("User", user, "first_name") or frappe.utils.get_fullname(user) or user
	context.show_desk = frappe.db.get_value("User", user, "user_type") == "System User"
	context.staff_cards = [{"title": t, "route": r, "hint": h} for (t, r, h) in cards]

	# Determine user's display role
	if user == "Administrator" or "System Manager" in roles:
		context.portal_role = "Admin"
	elif roles.intersection({"Store Manager", "Sales Store Manager", "Sales Manager"}):
		context.portal_role = "Manager"
	elif roles.intersection({"HR Manager", "HR User"}):
		context.portal_role = "HR"
	elif roles.intersection({"Sales Associate", "Store Associate"}):
		context.portal_role = "Associate"
	else:
		context.portal_role = "Staff"


def update_website_context(context):
	"""Give staff the same top bar and sidebar on My Account."""
	request = getattr(frappe.local, "request", None)
	path = request.path if request else ""
	if path.rstrip("/") == "/me" and frappe.session.user != "Guest":
		if is_staff(frappe.session.user) or "System Manager" in frappe.get_roles():
			context.show_sidebar = True
			context.website_sidebar = "Employee Side Bar"
			context.brand_html = "<span>Home</span>"
			context.template = "retail_store/templates/staff_account.html"
