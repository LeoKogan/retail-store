"""Idempotent setup for online shop shipping rates.

Called from retail_store.webshop.setup.setup_all, so it also runs on migrate and
from the cutover step that calls setup_all. It never overwrites rates or other
values staff have saved in Webshop Shipping Settings.
"""

from __future__ import annotations

import json
import os
import re

import frappe
from frappe.utils import cint

from retail_store.webshop.shipping import fsa_of, normalize_postal_code, postal_from_text

SETTINGS = "Webshop Shipping Settings"

# Example rates only, so shipping can be tested. Not carrier prices.
EXAMPLE_RATES = [
	{"distance_from_km": 0, "distance_to_km": 30, "order_from": 0, "order_to": 0, "rate": 8, "free_over": 75, "note": "Example: Calgary area"},
	{"distance_from_km": 30.01, "distance_to_km": 400, "order_from": 0, "order_to": 0, "rate": 12, "free_over": 100, "note": "Example: regional, e.g. Edmonton"},
	{"distance_from_km": 400.01, "distance_to_km": 1500, "order_from": 0, "order_to": 0, "rate": 16, "free_over": 150, "note": "Example: e.g. Vancouver"},
	{"distance_from_km": 1500.01, "distance_to_km": 0, "order_from": 0, "order_to": 0, "rate": 22, "free_over": 200, "note": "Example: rest of Canada, e.g. Toronto"},
]
EXAMPLE_FALLBACK_RATE = 25


def preferred_shipping_income_account(company: str) -> str | None:
	"""The company's existing Shipping Income account, if the chart has one."""
	abbr = frappe.db.get_value("Company", company, "abbr")
	name = f"Shipping Income - {abbr}"
	if frappe.db.exists("Account", {"name": name, "company": company, "is_group": 0, "root_type": "Income"}):
		return name
	return frappe.db.get_value(
		"Account",
		{"account_name": "Shipping Income", "company": company, "is_group": 0, "root_type": "Income"},
		"name",
	)


def find_shipping_income_account(company: str) -> str | None:
	"""Existing income account for shipping charges, or None. Never creates one."""
	preferred = preferred_shipping_income_account(company)
	if preferred:
		return preferred
	abbr = frappe.db.get_value("Company", company, "abbr")
	candidates = [
		f"Shipping Income - {abbr}",
		f"Shipping and Delivery Income - {abbr}",
		f"Shipping Revenue - {abbr}",
		f"Freight Income - {abbr}",
		f"Delivery Income - {abbr}",
	]
	for name in candidates:
		if frappe.db.exists("Account", {"name": name, "company": company, "is_group": 0, "root_type": "Income"}):
			return name
	rows = frappe.get_all(
		"Account",
		filters={"company": company, "is_group": 0, "root_type": "Income"},
		or_filters=[
			["account_name", "like", "%shipping%"],
			["account_name", "like", "%freight%"],
			["account_name", "like", "%delivery%"],
		],
		pluck="name",
	)
	return rows[0] if len(rows) == 1 else None


def ensure_shipping_income_account(company: str) -> str | None:
	"""Use an existing income account. Never create or change chart of accounts entries.

	Prefers a shipping, freight or delivery income account. Otherwise uses the
	company's existing default income account, then Sales.
	"""
	existing = find_shipping_income_account(company)
	if existing:
		return existing
	default = frappe.db.get_value("Company", company, "default_income_account")
	sales = frappe.db.get_value("Account", {"company": company, "account_name": "Sales", "is_group": 0}, "name")
	for name in (default, sales):
		if name and frappe.db.exists("Account", {"name": name, "company": company, "is_group": 0, "root_type": "Income"}):
			return name
	return None


def _store_matches_location(store: str, location_name: str | None, location_code: str | None) -> bool:
	store_l = (store or "").strip().lower()
	name_l = (location_name or "").strip().lower()
	code_l = (location_code or "").strip().lower()
	if not store_l:
		return False
	if store_l in {name_l, code_l}:
		return True
	if name_l and name_l in store_l:
		return True
	return bool(code_l and code_l in store_l.replace(" ", ""))


def _postal_from_address(address: str | None) -> str:
	exists = getattr(getattr(frappe, "db", None), "exists", None)
	if not address or not callable(exists) or not exists("Address", address):
		return ""
	return normalize_postal_code(frappe.db.get_value("Address", address, "pincode"))


def _seed_shipping_origins() -> dict:
	path = os.path.join(os.path.dirname(os.path.dirname(__file__)), "migration_data", "branding.json")
	try:
		with open(path, encoding="utf-8") as handle:
			return json.load(handle)
	except Exception:
		return {}


def store_postal_code(store: str | None) -> str:
	"""Postal code from settings, the origin store address, or migration seed data."""
	exists = getattr(getattr(frappe, "db", None), "exists", None)
	get_single = getattr(getattr(frappe, "db", None), "get_single_value", None)
	origin_store = get_single(SETTINGS, "origin_store") if callable(get_single) else None
	store = store or origin_store or "CFM West"
	configured = normalize_postal_code(get_single(SETTINGS, "origin_postal_code") if callable(get_single) else "")
	if configured and store == (origin_store or store):
		return configured
	if store and callable(exists) and exists("DocType", "Store Outlets"):
		meta = frappe.get_meta("Store Outlets")
		outlets = frappe.get_all("Store Outlets", fields=["*"], order_by="name")
		matches = [o for o in outlets if (o.get("name") or "").lower() == store.lower()]
		matches += [o for o in outlets if o not in matches and (o.get("warehouse") or "").lower().startswith(store.lower())]
		for outlet in matches:
			for field in ("address", "outlet_address"):
				address = outlet.get(field) if meta.has_field(field) else None
				code = _postal_from_address(address)
				if code:
					return code
	if store and callable(exists) and exists("DocType", "Retail Store Location"):
		for row in frappe.get_all(
			"Retail Store Location",
			fields=["location_name", "location_code", "address", "location_address"],
			limit_page_length=0,
		) or []:
			if not _store_matches_location(store, row.get("location_name"), row.get("location_code")):
				continue
			code = _postal_from_address(row.get("address")) or postal_from_text(row.get("location_address"))
			if code:
				return code
	seed = _seed_shipping_origins()
	origins = seed.get("shipping_origin_postal_codes") or {}
	if store and origins.get(store):
		return normalize_postal_code(origins.get(store))
	for location in seed.get("store_locations") or []:
		if store and _store_matches_location(store, location.get("location_name"), location.get("location_code")):
			code = postal_from_text(location.get("location_address") or location.get("street"))
			if code:
				return code
	return configured or ""


def setup_shipping(company: str | None = None) -> dict:
	if not frappe.db.exists("DocType", SETTINGS):
		return {"skipped": "DocType missing"}
	if not company:
		company = frappe.db.get_single_value("Webshop Settings", "company") or frappe.defaults.get_global_default("company")
	s = frappe.get_single(SETTINGS)
	changed = False
	seeded = False
	if not s.rates:
		# Seed examples only while the table is empty, and only once.
		if not cint(frappe.db.get_default("webshop_shipping_rates_seeded")):
			for row in EXAMPLE_RATES:
				s.append("rates", {"enabled": 1, **row})
			if not s.outside_area_rate:
				s.outside_area_rate = EXAMPLE_FALLBACK_RATE
			frappe.db.set_default("webshop_shipping_rates_seeded", "1")
			changed = seeded = True
	if not s.origin_store:
		s.origin_store = "CFM West"
		changed = True
	if not s.origin_postal_code:
		s.origin_postal_code = store_postal_code(s.origin_store)
		changed = True
	if not s.shipping_label:
		s.shipping_label = "Shipping"
		changed = True
	if not s.outside_area_action:
		s.outside_area_action = "Use fallback rate"
		changed = True
	if company:
		current = s.shipping_income_account
		valid = current and frappe.db.exists("Account", {"name": current, "company": company, "is_group": 0})
		dedicated = find_shipping_income_account(company)
		preferred = preferred_shipping_income_account(company)
		if preferred:
			if current != preferred:
				s.shipping_income_account = preferred
				frappe.db.set_default("webshop_shipping_fallback_account", "")
				changed = True
		elif not valid:
			account = ensure_shipping_income_account(company)
			if account:
				s.shipping_income_account = account
				frappe.db.set_default("webshop_shipping_fallback_account", "" if dedicated else account)
				changed = True
		elif dedicated and current != dedicated and current == frappe.db.get_default("webshop_shipping_fallback_account"):
			# Move an automatically chosen fallback to the shipping income account once it exists.
			s.shipping_income_account = dedicated
			frappe.db.set_default("webshop_shipping_fallback_account", "")
			changed = True
	if changed:
		s.flags.ignore_permissions = True
		s.save(ignore_permissions=True)
	zones = setup_zones()
	simple = setup_simple_delivery()
	from retail_store.webshop.country_tax import setup_country_taxes, setup_customer_country

	taxes = setup_country_taxes(company)
	from retail_store.webshop.province_tax import setup_province_taxes

	province_taxes = setup_province_taxes(company)
	setup_customer_country()
	return {"changed": changed, "seeded": seeded, "account": s.shipping_income_account, "zones": zones,
	        "simple_delivery": simple, "taxes": taxes, "province_taxes": province_taxes}


def shipping_income_account(company: str) -> str | None:
	preferred = preferred_shipping_income_account(company)
	if preferred:
		return preferred
	if frappe.db.exists("DocType", SETTINGS):
		account = frappe.db.get_single_value(SETTINGS, "shipping_income_account")
		if account and frappe.db.exists("Account", {"name": account, "company": company, "is_group": 0}):
			return account
	return ensure_shipping_income_account(company)


# Example zones and rates, labelled as examples. Not carrier prices.
ALBERTA_ZONE = "Alberta / local"
EXAMPLE_ZONES = [
	(ALBERTA_ZONE, ["AB"], "Example zone. The earlier distance bands were moved here."),
	("Rest of Western Canada", ["BC", "SK", "MB"], "Example zone."),
	("Ontario / Quebec", ["ON", "QC"], "Example zone."),
	("Atlantic", ["NB", "NS", "PE", "NL"], "Example zone."),
	("Territories", ["YT", "NT", "NU"], "Example zone."),
]
EXAMPLE_ZONE_RATES = {
	ALBERTA_ZONE: [
		{"service_name": "Express", "rate_type": "Flat", "rate": 15, "free_over": 150, "transit_time": "1 to 2 business days"},
		{"service_name": "Local delivery", "rate_type": "Local delivery", "rate": 6, "free_over": 50, "minimum_order": 25,
		 "local_radius_km": 25, "local_postal_codes": "T2, T3", "transit_time": "1 to 2 business days", "enabled": 0},
	],
	"Rest of Western Canada": [
		{"service_name": "Standard", "rate_type": "Flat", "rate": 14, "free_over": 100, "transit_time": "3 to 6 business days"},
		{"service_name": "Express", "rate_type": "Flat", "rate": 24, "free_over": 200, "transit_time": "1 to 3 business days"},
	],
	"Ontario / Quebec": [
		{"service_name": "Standard", "rate_type": "Flat", "rate": 18, "free_over": 150, "transit_time": "4 to 8 business days"},
		{"service_name": "Express", "rate_type": "Flat", "rate": 30, "free_over": 250, "transit_time": "2 to 3 business days"},
	],
	"Atlantic": [
		{"service_name": "Standard", "rate_type": "Flat", "rate": 20, "free_over": 150, "transit_time": "5 to 9 business days"},
		{"service_name": "Express", "rate_type": "Flat", "rate": 34, "free_over": 250, "transit_time": "2 to 4 business days"},
	],
	"Territories": [
		{"service_name": "Standard", "rate_type": "Flat", "rate": 28, "free_over": 250, "transit_time": "6 to 10 business days"},
		{"service_name": "Express", "rate_type": "Flat", "rate": 45, "free_over": 0, "transit_time": "2 to 5 business days"},
	],
}


def setup_zones() -> dict:
	"""Create example zones once, move existing distance bands into Alberta / local, add example rates once."""
	if not frappe.db.exists("DocType", "Webshop Shipping Zone") or not frappe.db.exists("DocType", SETTINGS):
		return {"skipped": "DocType missing"}
	created = []
	if not cint(frappe.db.get_default("webshop_shipping_zones_seeded")):
		for name, provinces, note in EXAMPLE_ZONES:
			if not frappe.db.exists("Webshop Shipping Zone", name):
				doc = frappe.get_doc(
					{
						"doctype": "Webshop Shipping Zone",
						"zone_name": name,
						"enabled": 1,
						"note": note,
						"provinces": [{"province": p} for p in provinces],
					}
				)
				doc.flags.ignore_permissions = True
				doc.insert(ignore_permissions=True)
				created.append(name)
		frappe.db.set_default("webshop_shipping_zones_seeded", "1")

	s = frappe.get_single(SETTINGS)
	changed = False
	# Existing distance bands (created before zones) move into Alberta / local and keep their prices.
	move_old_bands = not cint(frappe.db.get_default("webshop_shipping_bands_moved_to_zone"))
	if move_old_bands and frappe.db.exists("Webshop Shipping Zone", ALBERTA_ZONE):
		for row in s.rates or []:
			if not row.get("zone") and not row.get("service_name"):
				row.zone = ALBERTA_ZONE
				row.service_name = "Standard"
				row.rate_type = row.get("rate_type") or "Distance bands"
				if not row.get("transit_time"):
					row.transit_time = "2 to 5 business days"
				changed = True
	if move_old_bands and frappe.db.exists("Webshop Shipping Zone", ALBERTA_ZONE):
		frappe.db.set_default("webshop_shipping_bands_moved_to_zone", "1")
	if not cint(frappe.db.get_default("webshop_shipping_zone_rates_seeded")):
		for zone, rows in EXAMPLE_ZONE_RATES.items():
			if not frappe.db.exists("Webshop Shipping Zone", zone):
				continue
			for row in rows:
				s.append("rates", {"enabled": 1, "zone": zone, "note": "Example", **row})
		# Canada Post example rows, disabled until credentials are entered and staff enable them.
		for zone, _p, _n in EXAMPLE_ZONES:
			if frappe.db.exists("Webshop Shipping Zone", zone):
				s.append(
					"rates",
					{
						"enabled": 0,
						"zone": zone,
						"service_name": "Canada Post",
						"rate_type": "Canada Post",
						"note": "Example: enable after Canada Post API keys are entered",
					},
				)
		frappe.db.set_default("webshop_shipping_zone_rates_seeded", "1")
		changed = True
	if not s.get("default_item_weight_kg"):
		s.default_item_weight_kg = 0.5
		changed = True
	if not s.get("default_package_weight_kg"):
		s.default_package_weight_kg = 0.1
		changed = True
	for field, value in (("box_length_cm", 30), ("box_width_cm", 20), ("box_height_cm", 15)):
		if not s.get(field):
			s.set(field, value)
			changed = True
	if not s.get("canada_post_environment"):
		s.canada_post_environment = "Development"
		changed = True
	if changed:
		s.flags.ignore_permissions = True
		s.save(ignore_permissions=True)
	return {"created_zones": created, "changed": changed}


# Simpler checkout: pickup, local delivery in Calgary, Canada-wide and USA-wide.
CANADA_ZONE = "Canada-wide"
USA_ZONE = "United States"
ALL_PROVINCES = ["AB", "BC", "MB", "NB", "NL", "NS", "NT", "NU", "ON", "PE", "QC", "SK", "YT"]
# T3T (Tsuut'ina) and T3Z (Redwood Meadows) are outside the City of Calgary.
CALGARY_FSAS = [
	"T1Y",
	"T2A", "T2B", "T2C", "T2E", "T2G", "T2H", "T2J", "T2K", "T2L", "T2M", "T2N", "T2P", "T2R", "T2S", "T2T",
	"T2V", "T2W", "T2X", "T2Y", "T2Z",
	"T3A", "T3B", "T3C", "T3E", "T3G", "T3H", "T3J", "T3K", "T3L", "T3M", "T3N", "T3P", "T3R", "T3S",
]
SIMPLE_RATES = [
	{
		"enabled": 1, "zone": CANADA_ZONE, "service_name": "Local delivery in Calgary", "rate_type": "Local delivery",
		"rate": 10, "free_over": 0, "minimum_order": 0, "local_radius_km": 0,
		"local_postal_codes": ", ".join(CALGARY_FSAS), "note": "Example price: edit to set your price",
	},
	{
		"enabled": 1, "zone": CANADA_ZONE, "service_name": "Canada-wide shipping", "rate_type": "Flat",
		"rate": 20, "free_over": 0, "note": "Example price: edit to set your price",
	},
	{
		"enabled": 1, "zone": USA_ZONE, "service_name": "USA-wide shipping", "rate_type": "Flat",
		"rate": 35, "free_over": 0, "note": "Example price: edit to set your price",
	},
]

_NUMERIC_RATE_FIELDS = (
	"distance_from_km", "distance_to_km", "order_from", "order_to", "rate", "free_over", "weight_from_kg",
	"weight_to_kg", "minimum_order", "local_radius_km", "carrier_markup_percent", "carrier_markup_amount",
)
_TEXT_RATE_FIELDS = ("zone", "service_name", "transit_time", "rate_type", "local_postal_codes", "carrier_services", "note")


def previous_example_rates() -> list[dict]:
	"""Every rate row seeded before the simpler checkout options."""
	out = []
	for row in EXAMPLE_RATES:
		out.append({"zone": ALBERTA_ZONE, "service_name": "Standard", "rate_type": "Distance bands",
		            "transit_time": "2 to 5 business days", **row})
	for zone, rows in EXAMPLE_ZONE_RATES.items():
		for row in rows:
			out.append({"zone": zone, "note": "Example", **row})
	for zone, _p, _n in EXAMPLE_ZONES:
		out.append({"zone": zone, "service_name": "Canada Post", "rate_type": "Canada Post",
		            "note": "Example: enable after Canada Post API keys are entered"})
	return out


def is_unchanged_previous_example(row) -> bool:
	"""True only when every editable value matches a previously seeded example."""
	from retail_store.webshop.shipping import _get

	for example in previous_example_rates():
		same = True
		for key in _NUMERIC_RATE_FIELDS:
			try:
				actual = float(_get(row, key) or 0)
			except (TypeError, ValueError):
				same = False
				break
			if abs(actual - float(example.get(key) or 0)) > 1e-9:
				same = False
				break
		if same:
			for key in _TEXT_RATE_FIELDS:
				actual = _get(row, key) or ""
				if key == "rate_type" and not actual:
					actual = "Distance bands"
				if str(actual).strip() != str(example.get(key) or "").strip():
					same = False
					break
		if same:
			return True
	return False


def setup_simple_delivery() -> dict:
	"""Once: disable unchanged earlier example rates and add the simpler example options."""
	if not frappe.db.exists("DocType", "Webshop Shipping Zone") or not frappe.db.exists("DocType", SETTINGS):
		return {"skipped": "DocType missing"}
	flag = "webshop_simple_delivery_seeded"
	if cint(frappe.db.get_default(flag)):
		return {"changed": False}

	zones = [
		(CANADA_ZONE, {"provinces": [{"province": p} for p in ALL_PROVINCES],
		               "note": "Example zone: every Canadian province and territory."}),
		(USA_ZONE, {"countries": "US", "note": "Example zone: United States."}),
	]
	created = []
	for name, values in zones:
		if not frappe.db.exists("Webshop Shipping Zone", name):
			frappe.get_doc({"doctype": "Webshop Shipping Zone", "zone_name": name, "enabled": 1, **values}).insert(
				ignore_permissions=True
			)
			created.append(name)

	s = frappe.get_single(SETTINGS)
	disabled = 0
	for row in s.rates or []:
		if cint(row.enabled) and is_unchanged_previous_example(row):
			row.enabled = 0
			disabled += 1

	new_rows = [dict(r) for r in SIMPLE_RATES if frappe.db.exists("Webshop Shipping Zone", r["zone"])]
	for r in new_rows:
		s.append("rates", r)

	# Don't offer an extra fallback price if staff disable one of the options.
	if (s.outside_area_action or "Use fallback rate") == "Use fallback rate" and float(s.outside_area_rate or 0) == EXAMPLE_FALLBACK_RATE:
		s.outside_area_action = "Shipping not available"

	s.flags.ignore_permissions = True
	s.save(ignore_permissions=True)
	frappe.db.set_default(flag, "1")
	return {"changed": True, "disabled": disabled, "added": len(new_rows), "created_zones": created}
