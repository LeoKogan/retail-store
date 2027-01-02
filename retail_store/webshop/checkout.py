"""Single-page checkout for the online shop, guest by default.

Flow (modelled on Shopify's checkout): contact email, delivery details,
shipping method, payment method (Card via Helcim by default, PayPal, Stripe),
order summary. Placing the order creates the Customer, Contact and Addresses,
a submitted Sales Order and a submitted Payment Request, then sends the
shopper to the payment step. Payment itself happens on the gateway page.
"""

from __future__ import annotations

import json
import re
import secrets

import frappe
from frappe import _
from frappe.utils import cint, flt, fmt_money, nowdate

from retail_store.webshop import cart as cart_api

PROVINCES = {
	"AB": "Alberta",
	"BC": "British Columbia",
	"MB": "Manitoba",
	"NB": "New Brunswick",
	"NL": "Newfoundland and Labrador",
	"NS": "Nova Scotia",
	"NT": "Northwest Territories",
	"NU": "Nunavut",
	"ON": "Ontario",
	"PE": "Prince Edward Island",
	"QC": "Quebec",
	"SK": "Saskatchewan",
	"YT": "Yukon",
}
POSTAL_RE = re.compile(r"^[ABCEGHJ-NPRSTVXY]\d[ABCEGHJ-NPRSTV-Z][ ]?\d[ABCEGHJ-NPRSTV-Z]\d$", re.I)
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

# Shipping methods and thresholds are configured in Retail Store Settings.


def normalize_postal(code: str) -> str:
	code = re.sub(r"\s+", "", (code or "")).upper()
	return f"{code[:3]} {code[3:]}" if len(code) == 6 else code


US_STATES = {
	"AL": "Alabama", "AK": "Alaska", "AZ": "Arizona", "AR": "Arkansas", "CA": "California",
	"CO": "Colorado", "CT": "Connecticut", "DE": "Delaware", "DC": "District of Columbia", "FL": "Florida",
	"GA": "Georgia", "HI": "Hawaii", "ID": "Idaho", "IL": "Illinois", "IN": "Indiana", "IA": "Iowa",
	"KS": "Kansas", "KY": "Kentucky", "LA": "Louisiana", "ME": "Maine", "MD": "Maryland",
	"MA": "Massachusetts", "MI": "Michigan", "MN": "Minnesota", "MS": "Mississippi", "MO": "Missouri",
	"MT": "Montana", "NE": "Nebraska", "NV": "Nevada", "NH": "New Hampshire", "NJ": "New Jersey",
	"NM": "New Mexico", "NY": "New York", "NC": "North Carolina", "ND": "North Dakota", "OH": "Ohio",
	"OK": "Oklahoma", "OR": "Oregon", "PA": "Pennsylvania", "RI": "Rhode Island", "SC": "South Carolina",
	"SD": "South Dakota", "TN": "Tennessee", "TX": "Texas", "UT": "Utah", "VT": "Vermont",
	"VA": "Virginia", "WA": "Washington", "WV": "West Virginia", "WI": "Wisconsin", "WY": "Wyoming",
}
US_ZIP_RE = re.compile(r"^[0-9]{5}(?:-[0-9]{4})?$")


def validate_address(addr: dict, label: str) -> dict:
	from retail_store.webshop.shipping import normalize_country

	addr = {k: (v or "").strip() if isinstance(v, str) else v for k, v in (addr or {}).items()}
	country = normalize_country(addr.get("country"))
	if not country:
		frappe.throw(_("{0}: choose Canada or United States as the country.").format(label))
	if country == "United States":
		for field, name in (("address_line1", "street address"), ("city", "city"), ("province", "state"), ("postal_code", "ZIP code")):
			if not addr.get(field):
				frappe.throw(_("{0}: enter the {1}.").format(label, name))
		state = addr["province"].upper()
		if state not in US_STATES:
			by_name = {v.lower(): k for k, v in US_STATES.items()}
			state = by_name.get(addr["province"].lower(), "")
		if not state:
			frappe.throw(_("{0}: choose a US state.").format(label))
		if not US_ZIP_RE.match(addr["postal_code"]):
			frappe.throw(_("{0}: enter a valid US ZIP code, like 98101 or 98101-1234.").format(label))
		addr["province"] = state
		addr["province_name"] = US_STATES[state]
		addr["country"] = "United States"
		return addr
	for field, name in (("address_line1", "street address"), ("city", "city"), ("province", "province"), ("postal_code", "postal code")):
		if not addr.get(field):
			frappe.throw(_("{0}: enter the {1}.").format(label, name))
	province = addr["province"].upper()
	if province not in PROVINCES:
		by_name = {v.lower(): k for k, v in PROVINCES.items()}
		province = by_name.get(addr["province"].lower(), "")
	if not province:
		frappe.throw(_("{0}: choose a Canadian province or territory.").format(label))
	if not POSTAL_RE.match(addr["postal_code"]):
		frappe.throw(_("{0}: enter a valid Canadian postal code, like T2P 1J9.").format(label))
	from retail_store.webshop.province_tax import province_mismatch

	mismatch = province_mismatch(province, addr["postal_code"])
	if mismatch:
		frappe.throw(f"{label}: {mismatch}")
	addr["province"] = province
	addr["province_name"] = PROVINCES[province]
	addr["postal_code"] = normalize_postal(addr["postal_code"])
	addr["country"] = "Canada"
	return addr


def _money(value: float) -> str:
	return f"{value:,.0f}" if float(value).is_integer() else f"{value:,.2f}"


def shipping_methods(subtotal: float, province: str | None, postal_code: str | None, country: str | None = None) -> list[dict]:
	from retail_store.site_branding import setting

	def enabled(field):
		return bool(cint(frappe.db.get_single_value("Retail Store Settings", field)))

	postal = re.sub(r"\s+", "", postal_code or "").upper()
	prefixes = [p.strip().upper() for p in setting("local_delivery_postal_prefixes").split(",") if p.strip()]
	local_province = setting("local_delivery_province").upper()
	local = (
		bool(local_province) and (province or "").upper() == local_province
	) or not local_province
	if prefixes:
		local = local and any(postal.startswith(prefix) for prefix in prefixes)
	methods = [
		{
			"id": "pickup",
			"label": setting("web_pickup_label") or "Pick up in store",
			"amount": 0.0,
			"available": True,
		}
	]

	def add(method_id, label, minimum):
		minimum = flt(minimum)
		methods.append(
			{
				"id": method_id,
				"label": label,
				"amount": 0.0,
				"available": flt(subtotal) >= minimum,
				"note": None if flt(subtotal) >= minimum else "Free on orders $" + _money(minimum) + "+",
			}
		)

	from retail_store.webshop.shipping import normalize_country

	country = country or "Canada"
	canadian = normalize_country(country) == "Canada"

	if canadian and enabled("enable_local_delivery") and (local or not postal):
		minimum = flt(setting("local_delivery_free_minimum") or 0)
		# Keep the identifier used by orders already placed.
		add("calgary", setting("local_delivery_label") or "Local delivery", minimum)
	if canadian and enabled("enable_national_shipping"):
		add("canada", setting("national_shipping_label") or "Standard shipping",
		    flt(setting("national_shipping_free_minimum") or 0))
	# Shipping options by zone, rate type and service name (Webshop Shipping Settings).
	from retail_store.webshop.shipping import quote_shipping_options

	cart = None
	exists = getattr(getattr(frappe, "db", None), "exists", None)
	if callable(exists) and exists("DocType", "Webshop Shipping Settings"):
		if getattr(frappe, "session", None) is not None:
			cart = cart_api.get_cart()
		methods.extend(quote_shipping_options(postal_code, province, subtotal, cart, country=country))
	return methods


def _gateway_ready(kind: str) -> bool:
	try:
		if kind == "Helcim":
			if frappe.db.exists("DocType", "Helcim Online Settings"):  # Helcim app before the single page
				s = frappe.get_single("Helcim Online Settings")
				return bool(cint(s.enabled) and s.get_password("api_token", raise_exception=False))
			if not frappe.db.exists("DocType", "Helcim Settings"):
				return False
			from helcim_integration.api.online import is_ready

			return is_ready()
		if kind == "PayPal":
			if not frappe.db.exists("DocType", "PayPal Settings"):
				return False
			s = frappe.get_single("PayPal Settings")
			return bool(s.api_username and s.get_password("api_password", raise_exception=False) and s.signature)
		if kind == "Stripe":
			if not frappe.db.exists("DocType", "Stripe Settings"):
				return False
			name = frappe.db.get_value("Stripe Settings", {}, "name")
			if not name:
				return False
			s = frappe.get_doc("Stripe Settings", name)
			return bool(s.publishable_key and s.get_password("secret_key", raise_exception=False))
	except Exception:
		return False
	return False


def payment_methods() -> list[dict]:
	company = cart_api.company()
	out = []
	stripe_settings = frappe.db.get_value("Stripe Settings", {}, "name") if frappe.db.exists("DocType", "Stripe Settings") else None
	stripe_gateway = f"Stripe-{stripe_settings}" if stripe_settings else None
	for kind, label, gateway in (
		("Helcim", "Card (Helcim)", "Helcim"),
		("PayPal", "PayPal", "PayPal"),
		("Stripe", "Stripe", stripe_gateway or "Stripe"),
	):
		account = frappe.db.get_value("Payment Gateway Account", {"payment_gateway": gateway, "company": company}, "name")
		ready = bool(account) and _gateway_ready(kind)
		out.append({"id": kind, "label": label, "gateway": gateway, "account": account, "available": ready})
	return out


def loyalty_offer() -> dict | None:
	"""Loyalty wording built from the Loyalty Program on the site."""
	company = cart_api.company()
	rows = frappe.get_all(
		"Loyalty Program",
		filters={"company": company},
		fields=["name", "loyalty_program_name", "conversion_factor", "from_date", "to_date"],
		order_by="modified desc",
	)
	today = nowdate()
	rows = [r for r in rows if (not r.from_date or str(r.from_date) <= today) and (not r.to_date or str(r.to_date) >= today)]
	if not rows:
		return None
	lp = rows[0]
	tiers = frappe.get_all(
		"Loyalty Program Collection",
		filters={"parent": lp.name},
		fields=["collection_factor", "min_spent"],
		order_by="min_spent asc",
	)
	if not tiers or not flt(tiers[0].collection_factor):
		return None
	factor = flt(tiers[0].collection_factor)
	currency = frappe.db.get_value("Company", company, "default_currency") or "CAD"
	points_per_dollar = 1.0 / factor
	text = f"Join {lp.loyalty_program_name}: earn 1 loyalty point for every {fmt_money(factor, currency=currency)} you spend"
	if flt(lp.conversion_factor):
		text += f". Each point is worth {fmt_money(flt(lp.conversion_factor), currency=currency)}"
	text += "."
	return {
		"program": lp.name,
		"name": lp.loyalty_program_name,
		"collection_factor": factor,
		"conversion_factor": flt(lp.conversion_factor),
		"points_per_dollar": points_per_dollar,
		"text": text,
	}


def _customer_for_user(user: str) -> str | None:
	if not user or user == "Guest":
		return None
	customer = frappe.db.get_value("Portal User", {"user": user}, "parent")
	if customer and frappe.db.exists("Customer", customer):
		return customer
	contact = frappe.db.get_value("Contact", {"email_id": user}, "name")
	if contact:
		return frappe.db.get_value("Dynamic Link", {"parent": contact, "parenttype": "Contact", "link_doctype": "Customer"}, "link_name")
	return None


def _find_customer_by_email(email: str) -> str | None:
	contact = frappe.db.get_value("Contact", {"email_id": email}, "name")
	if not contact:
		return None
	return frappe.db.get_value("Dynamic Link", {"parent": contact, "parenttype": "Contact", "link_doctype": "Customer"}, "link_name")


def _grant_customer_role(user: str) -> None:
	"""Portal order pages only list a shopper's orders when the user has the Customer role."""
	if user and user not in ("Guest", "Administrator") and "Customer" not in frappe.get_roles(user):
		frappe.get_doc("User", user).add_roles("Customer")


def _link_portal_user(customer: str, user: str) -> None:
	if not customer or not user or user in ("Guest", "Administrator"):
		return
	doc = frappe.get_doc("Customer", customer)
	if not any(p.user == user for p in doc.portal_users):
		doc.append("portal_users", {"user": user})
		doc.flags.ignore_permissions = True
		doc.save(ignore_permissions=True)
	_grant_customer_role(user)


def _ensure_customer(email: str, full_name: str, phone: str, user: str, country: str = "Canada") -> str:
	customer = _customer_for_user(user) or _find_customer_by_email(email)
	if customer:
		return customer
	settings = cart_api.webshop_settings()
	doc = frappe.get_doc(
		{
			"doctype": "Customer",
			"customer_name": full_name or email,
			"customer_type": "Individual",
			"customer_group": settings.default_customer_group or "Individual",
			"territory": (
				country
				if country and frappe.db.exists("Territory", {"name": country, "is_group": 0})
				else frappe.db.get_value("Territory", {"is_group": 1, "parent_territory": ""}, "name")
				or frappe.db.get_value("Territory", {}, "name")
			),
		}
	)
	if frappe.get_meta("Customer").has_field("custom_country"):
		doc.custom_country = country
	doc.flags.ignore_permissions = True
	doc.flags.ignore_mandatory = True
	doc.insert(ignore_permissions=True)
	contact = frappe.get_doc(
		{
			"doctype": "Contact",
			"first_name": (full_name or email).split(" ")[0],
			"last_name": " ".join((full_name or "").split(" ")[1:]) or None,
			"email_ids": [{"email_id": email, "is_primary": 1}],
			"phone_nos": [{"phone": phone, "is_primary_mobile_no": 1}] if phone else [],
			"links": [{"link_doctype": "Customer", "link_name": doc.name}],
		}
	)
	contact.flags.ignore_permissions = True
	contact.flags.ignore_mandatory = True
	contact.insert(ignore_permissions=True)
	return doc.name


def _ensure_address(customer: str, addr: dict, kind: str, full_name: str, phone: str, email: str) -> str:
	existing = frappe.db.sql(
		"""select a.name from tabAddress a join `tabDynamic Link` dl on dl.parent = a.name and dl.parenttype = 'Address'
		where dl.link_doctype = 'Customer' and dl.link_name = %s and a.address_line1 = %s and a.pincode = %s and a.city = %s and a.country = %s and a.state in (%s, %s) limit 1""",
		(customer, addr["address_line1"], addr["postal_code"], addr["city"], addr.get("country") or "Canada",
		addr["province_name"], addr["province"]),
	)
	if existing:
		return existing[0][0]
	doc = frappe.get_doc(
		{
			"doctype": "Address",
			"address_title": full_name or customer,
			"address_type": kind,
			"address_line1": addr["address_line1"],
			"address_line2": addr.get("address_line2") or None,
			"city": addr["city"],
			"state": addr["province_name"],
			"pincode": addr["postal_code"],
			"country": addr.get("country") or "Canada",
			"phone": phone or None,
			"email_id": email,
			"links": [{"link_doctype": "Customer", "link_name": customer}],
		}
	)
	doc.flags.ignore_permissions = True
	doc.insert(ignore_permissions=True)
	return doc.name


def _record_customer_country(customer: str, country: str, address: str | None) -> None:
	"""Keep the customer's country and primary address in step with addresses saved at checkout."""
	updates = {}
	if frappe.get_meta("Customer").has_field("custom_country"):
		if not frappe.db.get_value("Customer", customer, "custom_country"):
			updates["custom_country"] = country
	if address and not frappe.db.get_value("Customer", customer, "customer_primary_address"):
		from frappe.contacts.doctype.address.address import render_address

		updates["customer_primary_address"] = address
		updates["primary_address"] = render_address(address, check_permissions=False)
	if updates:
		frappe.db.set_value("Customer", customer, updates, update_modified=False)


def _distance_shipping_enabled() -> bool:
	try:
		doctype = frappe.db.exists("DocType", "Webshop Shipping Settings")
		if not isinstance(doctype, (str, int)) or not doctype:
			return False
		return frappe.db.get_single_value("Webshop Shipping Settings", "enable_shipping") in (1, "1")
	except Exception:
		return False


def fulfillment_banner() -> str:
	"""Checkout banner text from Retail Store Settings flags. Does not change shipping methods."""
	from retail_store.site_branding import setting

	parts = []
	pickup = setting("web_pickup_label") or "Pick up in store"
	parts.append(pickup)
	if cint(frappe.db.get_single_value("Retail Store Settings", "enable_local_delivery")):
		label = setting("local_delivery_label") or "Local delivery"
		minimum = flt(setting("local_delivery_free_minimum") or 0)
		parts.append(label if not minimum else f"Free {label.split('(')[0].strip()} ${ _money(minimum) }+")
	if cint(frappe.db.get_single_value("Retail Store Settings", "enable_national_shipping")):
		label = setting("national_shipping_label") or "Standard shipping"
		minimum = flt(setting("national_shipping_free_minimum") or 0)
		parts.append(label if not minimum else f"Free {label.split('(')[0].strip()} ${ _money(minimum) }+")
	if _distance_shipping_enabled():
		parts.append("Shipping across Canada and the United States")
	return " · ".join(parts)


def checkout_context() -> dict:
	cart = cart_api.get_cart()
	priced = cart_api.priced_cart(cart) if cart else cart_api.priced_cart(None)
	user = frappe.session.user
	prefill = {}
	if user and user != "Guest":
		prefill["email"] = user
		prefill["full_name"] = frappe.db.get_value("User", user, "full_name")
	return {
		"cart": priced,
		"logged_in": bool(user and user != "Guest"),
		"prefill": prefill,
		"payment_methods": payment_methods(),
		"loyalty": loyalty_offer(),
		"provinces": PROVINCES,
		"us_states": US_STATES,
		"shipping_methods": shipping_methods(priced["subtotal"], None, None),
		"fulfillment_banner": fulfillment_banner(),
		"pickup_only": not cint(frappe.db.get_single_value("Retail Store Settings", "enable_local_delivery"))
		and not cint(frappe.db.get_single_value("Retail Store Settings", "enable_national_shipping"))
		and not _distance_shipping_enabled(),
	}


@frappe.whitelist(allow_guest=True)
def quote(shipping_method: str | None = None, province: str | None = None, postal_code: str | None = None, country: str | None = None):
	from retail_store.webshop.shipping import normalize_country

	destination = normalize_country(country)
	if not destination:
		frappe.throw(_("Choose Canada or United States as the country."))
	cart = cart_api.get_cart()
	base = cart_api.priced_cart(cart) if cart else cart_api.priced_cart(None)
	methods = shipping_methods(base["subtotal"], province, postal_code, country=destination)
	if shipping_method == "shipping":
		# Older pages sent "shipping"; use the cheapest available option.
		shipping_method = next((m["id"] for m in methods if m.get("cheapest") and m["available"]), shipping_method)
	chosen = next((m for m in methods if m["id"] == shipping_method and m["available"]), None)
	# Tax follows the delivery destination and the province the shopper picked.
	# Pickup is handed over in Alberta.
	from retail_store.webshop.province_tax import province_mismatch
	from retail_store.webshop.shipping import fsa_of, normalize_province, province_from_postal

	show_destination = bool(shipping_method) and shipping_method != "pickup"
	address_error = None
	amount = chosen["amount"] if chosen else 0.0
	if show_destination:
		tax_province = None
		if destination == "Canada":
			tax_province = normalize_province(province) or province_from_postal(postal_code)
			if province and fsa_of(postal_code):
				address_error = province_mismatch(province, postal_code)
		priced = cart_api.priced_cart(cart, amount, country=destination, province=tax_province)
	else:
		priced = _pickup_price(cart, amount) if cart else _pickup_price(None, 0.0)
	return {"cart": priced, "shipping_methods": methods, "selected": chosen["id"] if chosen else None,
			"address_error": address_error}


def _pickup_price(cart, amount: float = 0.0) -> dict:
	# Pickup is always taxed where the buyer takes the goods: Alberta.
	return cart_api.priced_cart(cart, amount, country="Canada", province="AB")


def _details(payload) -> dict:
	if isinstance(payload, str):
		payload = json.loads(payload)
	return payload or {}


@frappe.whitelist(allow_guest=True, methods=["POST"])
def place_order(details=None):
	data = _details(details)
	cart = cart_api.get_cart()
	if not cart or not cart_api.cart_items(cart):
		frappe.throw(_("Your cart is empty."))
	user = frappe.session.user

	email = (data.get("email") or "").strip().lower()
	if user != "Guest":
		email = user.lower()
	if not EMAIL_RE.match(email):
		frappe.throw(_("Enter a valid email address."))
	full_name = (data.get("full_name") or "").strip()
	if not full_name:
		frappe.throw(_("Enter your name."))
	phone = (data.get("phone") or "").strip()
	if len(re.sub(r"\D", "", phone)) < 10:
		frappe.throw(_("Enter a phone number with 10 digits."))

	method = data.get("shipping_method") or "pickup"
	pickup = method == "pickup"
	shipping = validate_address(data.get("shipping") or {}, _("Delivery address")) if not pickup else None
	same = cint(data.get("billing_same", 1))
	if same and shipping:
		billing = shipping
	elif data.get("billing"):
		billing = validate_address(data.get("billing") or {}, _("Billing address"))
	elif shipping:
		billing = shipping
	else:
		billing = validate_address(data.get("billing") or {}, _("Billing address"))

	base = cart_api.priced_cart(cart)
	methods = shipping_methods(
		base["subtotal"], (shipping or {}).get("province"), (shipping or {}).get("postal_code"),
		country=(shipping or {}).get("country"),
	)
	if method == "shipping":
		method = next((m["id"] for m in methods if m.get("cheapest") and m["available"]), method)
	chosen = next((m for m in methods if m["id"] == method), None)
	if not chosen or not chosen["available"]:
		frappe.throw(_("Choose an available shipping method."))
	if chosen.get("pending"):
		frappe.throw(_("Enter your postal code to see the shipping price."))
	if shipping:
		priced = cart_api.priced_cart(
			cart,
			chosen["amount"],
			country=shipping["country"],
			province=shipping["province"] if shipping["country"] == "Canada" else None,
		)
	else:
		# The goods are handed over in the store in Alberta, whatever the billing address.
		priced = _pickup_price(cart, chosen["amount"])

	pay = data.get("payment_method") or "Helcim"
	pm = next((p for p in payment_methods() if p["id"] == pay), None)
	if not pm or not pm["available"]:
		frappe.throw(_("That payment method is not available yet. Choose Card (Helcim)."))

	# Guests and website users cannot read Item, Account and pricing data that
	# ERPNext checks while it builds the Sales Order. Do the record creation as
	# Administrator, then put the shopper's session user back.
	shopper = frappe.session.user
	frappe.set_user("Administrator")
	try:
		return _create_order(data, cart, email, full_name, phone, shipping, billing, chosen, priced, pm, shopper, method, pay)
	finally:
		frappe.set_user(shopper)


def _create_order(data, cart, email, full_name, phone, shipping, billing, chosen, priced, pm, user, method, pay):
	country = (shipping or billing or {}).get("country") or "Canada"
	customer = _ensure_customer(email, full_name, phone, user, country=country)
	if user and user != "Guest":
		_link_portal_user(customer, user)
	ship_addr = _ensure_address(customer, shipping, "Shipping", full_name, phone, email) if shipping else None
	bill_addr = _ensure_address(customer, billing, "Billing", full_name, phone, email)
	_record_customer_country(customer, country, ship_addr or bill_addr)

	company = cart_api.company()
	so = frappe.new_doc("Sales Order")
	so.customer = customer
	so.company = company
	so.order_type = "Shopping Cart"
	so.transaction_date = nowdate()
	so.delivery_date = nowdate()
	so.selling_price_list = cart_api.price_list()
	so.currency = priced["currency"]
	so.contact_email = email
	so.customer_address = bill_addr
	if ship_addr:
		so.shipping_address_name = ship_addr
	for line in priced["lines"]:
		so.append(
			"items",
			{
				"item_code": line["item_code"],
				"qty": line["qty"],
				"rate": line["rate"],
				"delivery_date": nowdate(),
			},
		)
	if priced["tax_template"]:
		so.taxes_and_charges = priced["tax_template"]
		so.set("taxes", [])
		so.append_taxes_from_master()
	if chosen["amount"]:
		_add_shipping_charge(so, chosen)
	so.flags.ignore_permissions = True
	so.insert(ignore_permissions=True)
	so.submit()

	access_key = secrets.token_urlsafe(18)
	thanks = f"/checkout-thanks?order={so.name}&key={access_key}"
	pr = _make_payment_request(so, pm, email, thanks)

	cart.status = "Ordered"
	cart.sales_order = so.name
	cart.payment_request = pr.name
	cart.customer = customer
	cart.email = email
	cart.access_key = access_key
	cart.details_json = json.dumps(
		{
			"email": email,
			"full_name": full_name,
			"phone": phone,
			"shipping_method": method,
			"shipping_label": chosen["label"],
			"shipping_amount": chosen["amount"],
			"payment_method": pay,
			"guest": user == "Guest",
		}
	)
	cart.flags.ignore_permissions = True
	cart.save(ignore_permissions=True)
	frappe.db.commit()

	# make_payment_request marks the response as a redirect for Shopping Cart
	# orders. The checkout page expects JSON and redirects itself.
	if getattr(frappe.local, "response", None) is not None:
		frappe.local.response.pop("type", None)
		frappe.local.response.pop("location", None)
		frappe.local.response["type"] = "json"

	if pay == "Helcim":
		redirect = f"/helcim_checkout?payment_request={pr.name}"
	else:
		redirect = pr.get_payment_url()
	return {"sales_order": so.name, "payment_request": pr.name, "redirect_to": redirect, "thanks": thanks}



def _add_shipping_charge(so, chosen: dict) -> None:
	"""Add shipping as a charge row before GST, and make GST apply to it.

	GST rows set to "On Net Total" only tax the items, so on this order they are
	switched to "On Previous Row Total" of the shipping row, whose running total
	is the items plus shipping.
	"""
	from retail_store.webshop.shipping_setup import shipping_income_account

	account = shipping_income_account(so.company)
	if not account:
		frappe.throw(_("Shipping is not set up yet. Choose pick up in store."))
	rows = list(so.get("taxes") or [])
	so.set("taxes", [])
	so.append(
		"taxes",
		{
			"charge_type": "Actual",
			"account_head": account,
			"description": chosen["label"],
			"tax_amount": chosen["amount"],
		},
	)
	for row in rows:
		values = row.as_dict() if hasattr(row, "as_dict") else dict(row)
		for key in ("name", "idx", "parent", "parenttype", "parentfield", "doctype"):
			values.pop(key, None)
		if values.get("charge_type") == "On Net Total":
			values["charge_type"] = "On Previous Row Total"
			values["row_id"] = "1"
		so.append("taxes", values)


def _make_payment_request(so, pm: dict, email: str, return_url: str):
	from erpnext.accounts.doctype.payment_request.payment_request import make_payment_request

	previous = frappe.session.user
	try:
		# Payment Request creation checks staff permissions; the shopper is a guest or website user.
		frappe.set_user("Administrator")
		pr = make_payment_request(
			dt="Sales Order",
			dn=so.name,
			recipient_id=email,
			payment_gateway_account=pm["account"],
			submit_doc=1,
			return_doc=1,
			mute_email=1,
			order_type="Shopping Cart",
		)
	finally:
		frappe.set_user(previous)
	if isinstance(pr, dict):
		pr = frappe.get_doc("Payment Request", pr.get("name"))
	if frappe.get_meta("Payment Request").has_field("webshop_return_url"):
		frappe.db.set_value("Payment Request", pr.name, "webshop_return_url", return_url)
	return pr


def _cart_for_order(order: str, key: str):
	if not order or not key:
		return None
	name = frappe.db.get_value("Webshop Guest Cart", {"sales_order": order, "access_key": key}, "name")
	return frappe.get_doc("Webshop Guest Cart", name) if name else None


def thanks_context(order: str, key: str) -> dict | None:
	cart = _cart_for_order(order, key)
	if not cart:
		return None
	so = frappe.get_doc("Sales Order", order)
	pr_status = frappe.db.get_value("Payment Request", cart.payment_request, "status") if cart.payment_request else None
	details = json.loads(cart.details_json or "{}")
	currency = so.currency
	shipping_rows = [t for t in so.taxes if t.charge_type == "Actual"]
	shipping_amount = flt(sum(flt(t.tax_amount) for t in shipping_rows), 2)
	if details.get("shipping_method") == "pickup":
		shipping_label = frappe.db.get_single_value("Retail Store Settings", "web_pickup_label") or "Pick up in store"
	else:
		shipping_label = details.get("shipping_label") or (shipping_rows[0].description if shipping_rows else "Shipping")
	gst_amount = flt(flt(so.total_taxes_and_charges) - shipping_amount, 2)
	invoices = frappe.get_all("Sales Invoice Item", filters={"sales_order": order, "docstatus": 1}, pluck="parent")
	return {
		"order": so,
		"paid": pr_status == "Paid",
		"payment_status": pr_status,
		"details": details,
		"email": cart.email,
		"guest": bool(details.get("guest")),
		"has_account": bool(frappe.db.exists("User", cart.email)),
		"loyalty": loyalty_offer(),
		"invoices": sorted(set(invoices)),
		"formatted_total": fmt_money(so.grand_total, currency=currency),
		"key": key,
		"shipping_label": shipping_label,
		"shipping_amount": shipping_amount,
		"formatted_shipping": fmt_money(shipping_amount, currency=currency),
		"formatted_subtotal": fmt_money(so.net_total, currency=currency),
		"formatted_gst": fmt_money(gst_amount, currency=currency),
	}


@frappe.whitelist(allow_guest=True, methods=["POST"])
def create_account(order: str, key: str, password: str):
	"""Turn a guest order's details into a website account and enrol it in loyalty."""
	cart = _cart_for_order(order, key)
	if not cart:
		frappe.throw(_("This order link is not valid."))
	email = (cart.email or "").lower()
	if frappe.db.exists("User", email):
		frappe.throw(_("An account already exists for {0}. Sign in instead.").format(email))
	if not password or len(password) < 8:
		frappe.throw(_("Choose a password with at least 8 characters."))
	details = json.loads(cart.details_json or "{}")
	user = frappe.get_doc(
		{
			"doctype": "User",
			"email": email,
			"first_name": (details.get("full_name") or email).split(" ")[0],
			"last_name": " ".join((details.get("full_name") or "").split(" ")[1:]) or None,
			"user_type": "Website User",
			"send_welcome_email": 0,
			"new_password": password,
		}
	)
	user.flags.ignore_permissions = True
	user.flags.no_welcome_mail = True
	user.insert(ignore_permissions=True)
	_grant_customer_role(email)
	if cart.customer:
		customer = frappe.get_doc("Customer", cart.customer)
		if not any(p.user == email for p in customer.portal_users):
			customer.append("portal_users", {"user": email})
		offer = loyalty_offer()
		if offer and not customer.loyalty_program:
			customer.loyalty_program = offer["program"]
		customer.flags.ignore_permissions = True
		customer.save(ignore_permissions=True)
	frappe.db.commit()
	return {"ok": 1, "email": email}
