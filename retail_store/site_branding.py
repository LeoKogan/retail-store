"""Business details configured in Retail Store Settings, with standard ERPNext fallbacks."""

import re
from urllib.parse import quote

import frappe

SETTINGS = "Retail Store Settings"


def text(value):
	return str(value).strip() if value is not None else ""


def setting(field):
	return text(frappe.db.get_single_value(SETTINGS, field))


def short_name():
	"""Short name used as the prefix of staff reports; empty when nothing is configured."""
	short = setting("brand_short_name")
	if short:
		return short
	return site_name()


def site_name():
	name = setting("site_brand_name")
	if name:
		return name
	website = text(frappe.db.get_single_value("Website Settings", "app_name"))
	return website if website not in ("Frappe", "ERPNext") else ""


def prefixed(value, separator=" "):
	name = short_name()
	return f"{name}{separator}{value}" if name else value


def _url(value):
	value = text(value)
	if not value:
		return ""
	if re.match(r"^https?://", value, re.I):
		return value
	if "://" in value or re.match(r"^[a-z][a-z0-9+.-]*:", value, re.I):
		return ""
	return "https://" + value


def address_lines(address):
	if not address:
		return ""
	street = ", ".join(v for v in (text(address.get("address_line1")), text(address.get("address_line2"))) if v)
	place = " ".join(v for v in (text(address.get("city")), text(address.get("state")), text(address.get("pincode"))) if v)
	return ", ".join(v for v in (street, place) if v)


ADDRESS_FIELDS = ["name", "address_title", "address_line1", "address_line2", "city", "state", "pincode", "country", "disabled"]


def company_addresses(company):
	if not company:
		return []
	names = frappe.get_all(
		"Dynamic Link",
		filters={"parenttype": "Address", "link_doctype": "Company", "link_name": company},
		pluck="parent",
		order_by="creation asc",
	)
	result = []
	for name in dict.fromkeys(names or []):
		row = frappe.db.get_value("Address", name, ADDRESS_FIELDS, as_dict=True)
		if row and not row.get("disabled"):
			result.append(row)
	return result


def customer_defaults(pos_profile=None):
	"""Default city, province and country for a new customer's address."""
	city = setting("default_customer_city")
	province = setting("default_customer_province")
	country = setting("default_customer_country")
	if city and province and country:
		return {"city": city, "province": province, "country": country}
	company = frappe.db.get_value("POS Profile", pos_profile, "company") if pos_profile else None
	company = company or frappe.db.get_single_value("Global Defaults", "default_company")
	addresses = company_addresses(company)
	address = addresses[0] if addresses else {}
	return {
		"city": city or text(address.get("city")),
		"province": province or text(address.get("state")),
		"country": country or (text(frappe.db.get_value("Company", company, "country")) if company else "")
		or text(address.get("country")),
	}


def retail_branding(company=None):
	"""Jinja helper for receipts and other retail documents."""
	data = {}
	if company:
		data = frappe.db.get_value(
			"Company", company, ["company_name", "website", "phone_no", "email"], as_dict=True
		) or {}
	website = _url(setting("brand_website_url") or data.get("website"))
	handle = setting("brand_instagram")
	match = re.search(r"instagram\.com/([^/?#]+)", handle, re.I)
	if match:
		handle = match.group(1)
	handle = handle.lstrip("@").strip("/")

	rows = frappe.get_all(
		"Retail Store Location",
		filters={"parent": SETTINGS, "parenttype": SETTINGS, "parentfield": "store_locations"},
		fields=["location_name", "location_code", "address", "location_address"],
		order_by="idx asc",
	)
	locations = []
	for row in rows:
		address = ""
		if row.get("address"):
			address = address_lines(frappe.db.get_value("Address", row.get("address"), ADDRESS_FIELDS, as_dict=True))
		locations.append({
			"name": text(row.get("location_name")),
			"code": text(row.get("location_code")),
			"address": address or text(row.get("location_address")),
		})
	if not rows:
		for row in company_addresses(company):
			locations.append({"name": text(row.get("address_title")), "code": "", "address": address_lines(row)})

	name = site_name()
	return {
		"name": name,
		"alt": name or text(data.get("company_name")),
		"tagline": setting("brand_tagline"),
		"website": website,
		"website_display": re.sub(r"^https?://", "", website, flags=re.I).rstrip("/"),
		"instagram": handle,
		"instagram_url": "https://www.instagram.com/" + quote(handle, safe="._") + "/" if handle else "",
		"promotion": setting("receipt_promotion").replace("{instagram}", "@" + handle if handle else ""),
		"return_policy": setting("receipt_return_policy"),
		"public_portal_url": _url(setting("public_portal_url")),
		"phone": text(data.get("phone_no")),
		"email": text(data.get("email")),
		"heading": setting("store_locations_heading"),
		"locations": locations,
	}
