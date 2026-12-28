# Employee website landing page.
from html import escape

import frappe

# Title, route, short hint
STAFF_CARDS = [
	("My Shifts", "/manage-shifts", "Your schedule"),
	("Tasks", "/my-tasks", "ToDos assigned to you"),
	("Block time Off", "/block-time-off", "Leave / time off"),
	("Clock In/Out", "/clock", "Attendance check-in"),
	("Sales Goals", "/sales-goals", "Store goals"),
	("POS System", "/app/point-of-sale", "Point of Sale"),
	("My Account", "/me", "Account & portal home"),
]

STAFF_ROLES = {
	"System Manager",
	"HR Manager",
	"HR User",
	"Employee",
	"Employee Self Service",
	"Sales Associate",
	"Store Manager",
	"Sales Store Manager",
	"Sales Manager",
}


def get_context(context):
	user = frappe.session.user
	if user == "Guest":
		frappe.local.flags.redirect_location = "/login?redirect-to=/staff"
		raise frappe.Redirect

	roles = set(frappe.get_roles(user))
	is_staff = user == "Administrator" or bool(roles.intersection(STAFF_ROLES))
	if not is_staff:
		raise frappe.PermissionError(frappe._("The staff portal is only available to staff."))

	context.no_cache = 1
	context.show_sidebar = False

	cards = list(STAFF_CARDS)

	# Only show POS link if user can create Sales Invoice
	if not frappe.has_permission("Sales Invoice", "create"):
		cards = [(t, r, h) for (t, r, h) in cards if r != "/app/point-of-sale"]

	if frappe.db.exists("Web Page", {"route": "labels", "published": 1}):
		cards.insert(-1, ("Labels", "/labels", "Label Creator"))
	elif frappe.db.exists("Web Page", {"route": "label-creator", "published": 1}):
		cards.insert(-1, ("Labels", "/label-creator", "Label Creator"))

	context.title = "Staff portal"
	company = frappe.db.get_default("company")
	context.brand_html = escape(company) if company else "Retail"
	context.full_name = frappe.utils.get_fullname(user) or user
	context.staff_cards = [{"title": t, "route": r, "hint": h} for (t, r, h) in cards]

	# Determine user's display role
	if user == "Administrator" or "System Manager" in roles:
		context.portal_role = "Admin"
	elif roles.intersection({"Store Manager", "Sales Store Manager", "Sales Manager"}):
		context.portal_role = "Manager"
	elif roles.intersection({"HR Manager", "HR User"}):
		context.portal_role = "HR"
	elif "Sales Associate" in roles:
		context.portal_role = "Associate"
	else:
		context.portal_role = "Staff"
