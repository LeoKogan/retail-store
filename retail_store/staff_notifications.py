"""Staff notifications: each notification type says which roles may receive it and how.

Staff choose their own notifications on /my-notifications. Roles are checked again whenever a
report is sent. SMS goes through Frappe's SMS Settings; no credentials are kept here.
"""

import json
import re
import unicodedata

import frappe
from frappe import _
from frappe.utils import cint

TYPE = "Staff Notification Type"
SUBSCRIPTION = "Staff Notification Subscription"
HOURLY = "Hourly Sales"
NIGHTLY = "Nightly Sales Report"
PRODUCT_HEALTH = "Product Health"
REGISTER_DISCREPANCY = "Register Discrepancy"
METHODS = ("Email", "SMS")

# Two concatenated GSM-7 SMS segments hold 153 characters each.
MAX_TEXT = 300

DEFAULT_TYPES = {
	HOURLY: ("Sales today and in the last hour, compared with today's goal. The last one of the day includes cash.", ["Employee", "Store Manager"]),
	NIGHTLY: ("The day's and the month's sales, sales by employee, and sales that need a look.", ["Store Manager"]),
	PRODUCT_HEALTH: ("Daily list of products with stock, picture, price, brand or SKU problems.", ["Store Manager"]),
	REGISTER_DISCREPANCY: ("Sent when a register closes and the counted cash differs from the expected cash by more than the amount set in Retail Store Settings.", ["Store Manager"]),
}


def parse_emails(text):
	found = []
	for part in re.split(r"[,;\n]", str(text or "")):
		part = part.strip()
		if part and "@" in part and part.lower() not in [f.lower() for f in found]:
			found.append(part)
	return found


def normalize_mobile(value):
	"""Canadian numbers with 10 digits get +1, as the clock messages do."""
	raw = str(value or "").strip()
	digits = "".join(ch for ch in raw if ch in "0123456789")
	if not digits:
		return ""
	if len(digits) == 10 and not raw.startswith("+"):
		return "+1" + digits
	if raw.startswith("+") or (len(digits) == 11 and digits.startswith("1")):
		return "+" + digits
	return digits


def user_employee(user):
	"""The active Employee linked to a user, or None."""
	return frappe.db.get_value("Employee", {"user_id": user, "status": "Active"}, "name")


def user_email(user):
	if not user:
		return ""
	email = frappe.db.get_value("User", user, "email") or (user if "@" in user else "")
	return (email or "").strip()


def current_roles(user):
	"""Roles the user has now. A disabled user has none."""
	if not user or user == "Guest":
		return set()
	if user != "Administrator" and not cint(frappe.db.get_value("User", user, "enabled")):
		return set()
	return set(frappe.get_roles(user))


def allowed_methods(access_rows, roles):
	"""Methods a person with these roles may use for one notification type."""
	methods = set()
	for row in access_rows:
		if row.get("role") in roles:
			if cint(row.get("allow_email")):
				methods.add("Email")
			if cint(row.get("allow_sms")):
				methods.add("SMS")
	return methods


def subscription_mobile(sub):
	if sub and cint(sub.get("custom_mobile")):
		return (sub.get("mobile") or "").strip()
	employee = sub.get("employee") if sub else None
	if employee:
		return (frappe.db.get_value("Employee", employee, "cell_number") or "").strip()
	return (sub.get("mobile") or "").strip() if sub else ""


def get_subscribers(notification, record_notes=False):
	"""Email and SMS recipients now allowed to receive this notification, plus skipped ones."""
	result = {"Email": [], "SMS": [], "missing": []}
	if not frappe.db.exists(TYPE, notification):
		return result

	def add_email(address):
		address = (address or "").strip()
		if "@" not in address:
			return False
		if address.lower() not in [a.lower() for a in result["Email"]]:
			result["Email"].append(address)
		return True

	for address in parse_emails(frappe.db.get_value(TYPE, notification, "also_send_to")):
		add_email(address)

	access = frappe.get_all(
		"Staff Notification Access",
		filters={"parenttype": TYPE, "parent": notification},
		fields=["role", "allow_email", "allow_sms"],
		limit_page_length=0,
	)
	choices = frappe.get_all(
		"Staff Notification Subscription Item",
		filters={"parenttype": SUBSCRIPTION, "parentfield": "subscriptions", "notification": notification},
		fields=["parent", "method"],
		limit_page_length=0,
	)
	if not choices:
		return result
	wanted = {}
	for row in choices:
		wanted.setdefault(row.parent, set()).add(row.method)

	subs = frappe.get_all(
		SUBSCRIPTION,
		filters={"name": ["in", list(wanted)], "enabled": 1},
		fields=["name", "user", "employee", "mobile", "custom_mobile", "delivery_note"],
		order_by="creation asc",
		limit_page_length=0,
	)
	for sub in subs:
		# A removed role stops delivery even if the saved choice is still there.
		allowed = allowed_methods(access, current_roles(sub.user))
		methods = wanted.get(sub.name, set()) & allowed
		if not methods:
			continue
		employee_active = not sub.user or bool(user_employee(sub.user)) or not sub.employee
		notes = []
		label = sub.user or sub.name
		if not employee_active:
			notes.append(f"{label}: employee is not active, skipped")
			methods = set()
		for method in METHODS:
			if method not in methods:
				continue
			if method == "Email":
				if not add_email(user_email(sub.user)):
					notes.append(f"{label}: no email address, Email skipped")
			else:
				number = normalize_mobile(subscription_mobile(sub))
				if not number:
					notes.append(f"{label}: no mobile number, SMS skipped")
				elif number not in result["SMS"]:
					result["SMS"].append(number)
		result["missing"].extend(notes)
		note = "; ".join(notes)
		if record_notes and (sub.delivery_note or "") != note:
			frappe.db.set_value(SUBSCRIPTION, sub.name, "delivery_note", note, update_modified=False)
	return result


def has_subscribers(subscribers):
	return bool(subscribers["Email"] or subscribers["SMS"])


def plain(text):
	"""ASCII text, so accented names don't turn an SMS into shorter Unicode segments."""
	text = unicodedata.normalize("NFKD", str(text or "")).encode("ascii", "ignore").decode("ascii")
	return " ".join(re.sub(r"[\[\]{}\\^~`|]", " ", text).split())


def join_text(lines, last=None):
	"""Join lines into at most MAX_TEXT characters, keeping the last line (cash difference)."""
	body = "\n".join(plain(line) for line in lines if line)
	tail = plain(last) if last else ""
	if len(tail) > 120:
		tail = tail[:117] + "..."
	room = MAX_TEXT - (len(tail) + 1 if tail else 0)
	if len(body) > room:
		body = body[: room - 3].rstrip() + "..."
	return body + ("\n" + tail if tail else "")


def send_texts(numbers, message):
	"""Send one text to each number through Frappe. A failure is logged and doesn't stop other recipients."""
	if not numbers or not message:
		return False
	sent = False
	try:
		from frappe.core.doctype.sms_settings.sms_settings import send_sms

		if not frappe.db.get_single_value("SMS Settings", "sms_gateway_url"):
			raise RuntimeError("SMS Settings has no SMS gateway. Configure SMS Settings to send sales texts.")
	except Exception:
		frappe.log_error(title="Sales text message failed", message=frappe.get_traceback())
		return False
	for index, number in enumerate(numbers, 1):
		try:
			send_sms([number], message, success_msg=False)
			sent = True
		except Exception:
			# Frappe's own gateway errors can name the number; keep this entry free of contact details.
			frappe.log_error(
				title="Sales text message failed",
				message=f"Sending a sales text to recipient {index} of {len(numbers)} failed. "
				"Check SMS Settings and the Error Log for gateway errors.",
			)
	return sent


def deliver(notification, subscribers, email_builder, text_builder):
	"""Send by every subscribed method. Email and SMS fail independently.

	The builders are called only when there is someone to receive that method."""
	delivered = False
	if subscribers["Email"]:
		try:
			frappe.sendmail(recipients=subscribers["Email"], **email_builder())
			delivered = True
		except Exception:
			frappe.log_error(title=f"{notification} email failed", message=frappe.get_traceback())
	if subscribers["SMS"]:
		try:
			delivered = send_texts(subscribers["SMS"], text_builder()) or delivered
		except Exception:
			frappe.log_error(title=f"{notification} text failed", message=frappe.get_traceback())
	return delivered




def seed_defaults():
	"""Create missing notification types. Existing types keep the roles and mailboxes a manager set."""
	for name, (description, roles) in DEFAULT_TYPES.items():
		if frappe.db.exists(TYPE, name):
			continue
		existing = [role for role in roles if frappe.db.exists("Role", role)]
		frappe.get_doc(
			{
				"doctype": TYPE,
				"notification_name": name,
				"description": description,
				"allowed_roles": [{"role": role, "allow_email": 1, "allow_sms": 1} for role in existing],
			}
		).insert(ignore_permissions=True)


# ---------------------------------------------------------------- self-service page


def require_staff_user():
	from retail_store.staff import is_staff

	user = frappe.session.user
	if not user or user == "Guest" or not is_staff(user):
		raise frappe.PermissionError(_("Notifications are only available to staff."))
	return user


def allowed_types(user):
	"""{notification type: set of methods} for the types this user may choose."""
	roles = current_roles(user)
	if not roles:
		return {}
	access = frappe.get_all(
		"Staff Notification Access",
		filters={"parenttype": TYPE, "role": ["in", sorted(roles)]},
		fields=["parent", "role", "allow_email", "allow_sms"],
		limit_page_length=0,
	)
	grouped = {}
	for row in access:
		grouped.setdefault(row.parent, []).append(row)
	result = {}
	for name, rows in grouped.items():
		methods = allowed_methods(rows, roles)
		if methods:
			result[name] = methods
	return result


def _own_subscription(user):
	name = frappe.db.get_value(SUBSCRIPTION, {"user": user}, "name")
	return frappe.get_doc(SUBSCRIPTION, name) if name else None


@frappe.whitelist()
def get_my_notifications():
	user = require_staff_user()
	return my_notifications(user)


def my_notifications(user):
	sub = _own_subscription(user)
	employee = user_employee(user)
	allowed = allowed_types(user)
	chosen = {}
	if sub:
		for row in sub.get("subscriptions") or []:
			chosen.setdefault(row.notification, []).append(row.method)
	types = []
	if allowed:
		for row in frappe.get_all(
			TYPE,
			filters={"name": ["in", sorted(allowed)]},
			fields=["name", "description"],
			order_by="creation asc",
			limit_page_length=0,
		):
			types.append(
				{
					"name": row.name,
					"description": row.description or "",
					"allowed": [m for m in METHODS if m in allowed[row.name]],
					"selected": [m for m in chosen.get(row.name, []) if m in allowed[row.name]],
				}
			)
	if sub and cint(sub.get("custom_mobile")):
		mobile = sub.get("mobile") or ""
	elif employee:
		mobile = frappe.db.get_value("Employee", employee, "cell_number") or ""
	else:
		mobile = (sub.get("mobile") or "") if sub else ""
	return {
		"email": user_email(user),
		"mobile": mobile,
		"disabled": bool(sub and not cint(sub.get("enabled"))),
		"notifications": types,
	}


@frappe.whitelist(methods=["POST"])
def save_my_notifications(choices, mobile=None):
	"""Save only the signed-in user's choices. choices: {notification type: [methods]}."""
	user = require_staff_user()
	if isinstance(choices, str):
		try:
			choices = json.loads(choices)
		except ValueError:
			frappe.throw(_("The notification choices are not valid."))
	if not isinstance(choices, dict):
		frappe.throw(_("The notification choices are not valid."))

	allowed = allowed_types(user)
	for name, methods in choices.items():
		if name not in allowed:
			raise frappe.PermissionError(_("You are not allowed to change the {0} notification.").format(name))
		if not isinstance(methods, list) or any(m not in METHODS for m in methods):
			frappe.throw(_("Choose Email or SMS."))
		for method in methods:
			if method not in allowed[name]:
				raise frappe.PermissionError(
					_("You are not allowed to receive {0} by {1}.").format(name, method)
				)

	# One subscription per user: lock the user while creating or changing it.
	frappe.db.get_value("User", user, "name", for_update=True)
	sub = _own_subscription(user)
	if sub and not cint(sub.get("enabled")):
		frappe.throw(_("A manager has turned off your notifications."))
	employee = user_employee(user)
	if not sub:
		sub = frappe.new_doc(SUBSCRIPTION)
		sub.user = user
		sub.enabled = 1
	sub.employee = employee

	rows = [
		{"notification": row.notification, "method": row.method}
		for row in (sub.get("subscriptions") or [])
		if row.notification not in choices
	]
	for name, methods in choices.items():
		for method in METHODS:
			if method in methods:
				rows.append({"notification": name, "method": method})
	sub.set("subscriptions", rows)

	if mobile is not None:
		mobile = str(mobile).strip()
		default = (frappe.db.get_value("Employee", employee, "cell_number") or "") if employee else ""
		if mobile and mobile != default.strip() and (not re.fullmatch(r"\+?[0-9 ().-]+", mobile) or not 10 <= len(re.sub(r"\D", "", mobile)) <= 15):
			frappe.throw(_("Enter a valid mobile number, for example 403-555-0123."))
		if mobile and normalize_mobile(mobile) == normalize_mobile(default):
			sub.custom_mobile = 0
			sub.mobile = default
		else:
			# Only the number used for these messages changes; the Employee record stays as it is.
			sub.custom_mobile = 1
			sub.mobile = normalize_mobile(mobile)
	sub.save(ignore_permissions=True)
	result = my_notifications(user)
	sms = any(
		row.method == "SMS" and allowed.get(row.notification) and "SMS" in allowed[row.notification]
		for row in sub.get("subscriptions") or []
	)
	if sms and not result["mobile"]:
		result["warning"] = _("Saved. Add a mobile number to receive the notifications you set to SMS.")
	return result
