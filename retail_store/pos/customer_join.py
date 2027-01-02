"""Customers add themselves to the sale on the customer display (/register-display).

The display runs in a staff login but faces the public. So nothing here returns more than one
person's first name, and never a list of matches, a phone number, an email or a customer ID.

The sale itself lives in the register's browser. Joining leaves a note under the sale's key;
the register of that sale picks it up, changes the customer and prices the sale again, the
same way as when the cashier chooses a customer.
"""

from __future__ import annotations

import re

import frappe
from frappe import _
from frappe.rate_limiter import rate_limit

from retail_store.pos.access import check_profile, require_till
from retail_store.pos.customer import _digits
from retail_store.store_credit import is_walk_in_customer

JOIN_KEY = "retail_web_pos_join"
JOIN_SECONDS = 15 * 60


def is_named(customer: str | None) -> bool:
	"""A real customer, not the one that a sale without a customer gets."""
	return bool(customer) and not is_walk_in_customer(customer)


def first_name_of(customer: str) -> str:
	"""All that the customer display may show of a customer. Empty for a business."""
	row = frappe.db.get_value("Customer", customer, ["customer_name", "customer_type", "first_name"], as_dict=True)
	if not row:
		return ""
	name = row.first_name
	if not name and row.customer_type == "Individual":
		name = (row.customer_name or "").split(",")[-1]  # also "Smith, Ana"
	return ((name or "").split() or [""])[0]


def display_customer(payload: dict, sale_key: str | None) -> dict:
	"""What the customer display knows of the sale's customer, in place of their record."""
	named = is_named(payload.get("customer"))
	return {
		"customer": None,
		"customer_name": None,
		"has_customer": named,
		"customer_first_name": first_name_of(payload["customer"]) if named else "",
		"sale_key": sale_key,
		# A customer can't change once something is paid or returned, as on the register.
		"can_join": bool(sale_key and not named and not payload.get("payments") and not payload.get("exchange")),
	}


def _key(pos_profile: str, sale_key: str) -> str:
	return f"{JOIN_KEY}:{pos_profile}:{sale_key}"


def waiting(pos_profile: str, sale_key: str | None) -> str | None:
	return frappe.cache().get_value(_key(pos_profile, sale_key), expires=True) if sale_key else None


def forget(pos_profile: str, sale_key: str | None) -> None:
	if sale_key:
		frappe.cache().delete_value(_key(pos_profile, sale_key))


def _check_sale(pos_profile: str, sale_key: str) -> None:
	"""Only the sale that is on the display now can be joined."""
	from retail_store.pos.register import shown_sale

	require_till()
	check_profile(pos_profile)
	shown = shown_sale(pos_profile)
	if not sale_key or shown.get("sale_key") != sale_key or not shown.get("can_join"):
		frappe.throw(_("This sale can't take a customer any more."))


def _join(pos_profile: str, sale_key: str, customer: str) -> dict:
	frappe.cache().set_value(_key(pos_profile, sale_key), customer, expires_in_sec=JOIN_SECONDS)
	return {"joined": True, "first_name": first_name_of(customer)}


def _customers(field: str, value) -> list:
	rows = frappe.get_all(
		"Customer",
		filters={field: value, "disabled": 0, "is_internal_customer": 0},
		fields=["name", "customer_name", field],
		order_by="creation asc",
		limit=0,
	)
	return [row for row in rows if is_named(row.name)]


def _with_email(email: str) -> list:
	return _customers("email_id", email)


def _with_phone(phone: str) -> list:
	tail = _digits(phone)[-10:]
	# Numbers are stored as they were typed, so the last 10 digits are compared.
	return [row for row in _customers("mobile_no", ["like", f"%{tail[-4:]}%"]) if _digits(row.mobile_no)[-10:] == tail]


def _is_phone(value: str) -> bool:
	return bool(re.fullmatch(r"[\d\s()+.-]+", value)) and 10 <= len(_digits(value)) <= 15


def _plain(name: str | None) -> str:
	return " ".join((name or "").casefold().split())


def _only(rows: list) -> str | None:
	"""The customer, when all the records are of one person."""
	return rows[0].name if len({_plain(row.customer_name) for row in rows}) == 1 else None


@frappe.whitelist(methods=["POST"])
@rate_limit(key="pos_profile", limit=30, seconds=5 * 60)
def find_me(pos_profile: str, sale_key: str, contact: str) -> dict:
	"""A returning customer types their whole phone number or email."""
	_check_sale(pos_profile, sale_key)
	contact = (contact or "").strip()
	if "@" in contact:
		if not frappe.utils.validate_email_address(contact):
			return {"error": _("Check your email address.")}
		rows, other = _with_email(contact), _("phone number")
	elif _is_phone(contact):
		rows, other = _with_phone(contact), _("email")
	else:
		return {"error": _("Enter your whole phone number, with the area code, or your email.")}
	if not rows:
		return {"joined": False}
	customer = _only(rows)
	if not customer:
		return {"error": _("We need one more detail to find you. Try your {0} instead.").format(other)}
	return _join(pos_profile, sale_key, customer)


@frappe.whitelist(methods=["POST"])
@rate_limit(key="pos_profile", limit=30, seconds=5 * 60)
def add_me(
	pos_profile: str, sale_key: str, first_name: str = "", last_name: str = "", email: str = "", phone: str = ""
) -> dict:
	"""A new customer. Someone we already have is used as they are, and their record isn't changed."""
	from retail_store.pos.customer import quick_create_customer

	_check_sale(pos_profile, sale_key)
	first_name, last_name = " ".join(first_name.split()), " ".join(last_name.split())
	email, phone = email.strip().lower(), phone.strip()
	if not first_name or not last_name:
		return {"error": _("Enter your first and last name.")}
	if not email or not frappe.utils.validate_email_address(email):
		return {"error": _("Check your email address.")}
	if not _is_phone(phone):
		return {"error": _("Check your phone number. It needs the area code.")}

	name = _plain(f"{first_name} {last_name}")
	rows = _with_email(email)
	same_name = [row for row in rows if _plain(row.customer_name) == name]
	# People of one household can share a phone number, so there the name has to match too.
	same_name = same_name or [row for row in _with_phone(phone) if not rows and _plain(row.customer_name) == name]
	customer = same_name[0].name if same_name else _only(rows) if rows else None
	if rows and not customer:
		return {"error": _("Please ask the cashier to add you.")}
	if not customer:
		if not frappe.has_permission("Customer", "create"):
			return {"error": _("Please ask the cashier to add you.")}
		customer = quick_create_customer(
			first_name=first_name, last_name=last_name, email_id=email, mobile_no=phone,
			pos_profile=pos_profile, allow_duplicate=1,
		)["customer"]
	return _join(pos_profile, sale_key, customer)


@frappe.whitelist()
def get_waiting_customer(pos_profile: str, sale_key: str) -> dict | None:
	"""For the register: who added themselves to this sale on the customer display."""
	require_till()
	check_profile(pos_profile)
	customer = waiting(pos_profile, sale_key)
	if not customer:
		return None
	return {"customer": customer, "customer_name": frappe.db.get_value("Customer", customer, "customer_name")}


@frappe.whitelist(methods=["POST"])
def show_empty_sale(pos_profile: str, sale_key: str, customer: str | None = None) -> None:
	"""The register has a sale without products: a new one, or one that was emptied."""
	from retail_store.pos.register import _publish_display

	require_till()
	check_profile(pos_profile)
	_publish_display(
		pos_profile, {"items": [], "grand_total": 0, "item_count": 0, "customer": customer}, sale_key=sale_key
	)
