"""Shipping prices for the online shop, by distance and order amount.

Distance is the straight-line (haversine) distance from the origin store's
postal code area to the shopper's postal code area (the first 3 characters,
the FSA). FSA centres come from the GeoNames Canadian postal codes
(www.geonames.org, CC BY 4.0), stored in data/ca_fsa_centroids.json.

Rates are edited by staff in Desk: Webshop Shipping Settings.
"""

from __future__ import annotations

import json
import math
import os
import re

EARTH_RADIUS_KM = 6371.0088

POSTAL_RE = re.compile(r"^[ABCEGHJ-NPRSTVXY]\d[ABCEGHJ-NPRSTV-Z](?:[ ]?\d[ABCEGHJ-NPRSTV-Z]\d)?$", re.I)
POSTAL_FIND_RE = re.compile(r"[ABCEGHJ-NPRSTVXY]\d[ABCEGHJ-NPRSTV-Z]\s?\d[ABCEGHJ-NPRSTV-Z]\d", re.I)

_centroids: dict | None = None


def load_centroids() -> dict:
	global _centroids
	if _centroids is None:
		path = os.path.join(os.path.dirname(__file__), "data", "ca_fsa_centroids.json")
		with open(path, encoding="utf-8") as f:
			_centroids = json.load(f)
	return _centroids


def fsa_of(postal_code: str | None) -> str | None:
	code = re.sub(r"\s+", "", postal_code or "").upper()
	if not code or not POSTAL_RE.match(code):
		return None
	return code[:3]


def normalize_postal_code(postal_code: str | None) -> str:
	code = re.sub(r"\s+", "", postal_code or "").upper()
	if len(code) == 6 and fsa_of(code):
		return f"{code[:3]} {code[3:]}"
	return ""


def postal_from_text(value: str | None) -> str:
	match = POSTAL_FIND_RE.search(value or "")
	return normalize_postal_code(match.group(0) if match else "")


def centroid(postal_code: str | None, centroids: dict | None = None) -> tuple[float, float] | None:
	fsa = fsa_of(postal_code)
	if not fsa:
		return None
	point = (centroids if centroids is not None else load_centroids()).get(fsa)
	return (float(point[0]), float(point[1])) if point else None


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
	p1, p2 = math.radians(lat1), math.radians(lat2)
	dp = p2 - p1
	dl = math.radians(lon2 - lon1)
	a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
	return 2 * EARTH_RADIUS_KM * math.asin(math.sqrt(a))


def distance_km(origin_postal: str | None, dest_postal: str | None, centroids: dict | None = None) -> float | None:
	a = centroid(origin_postal, centroids)
	b = centroid(dest_postal, centroids)
	if not a or not b:
		return None
	return haversine_km(a[0], a[1], b[0], b[1])


def _flt(value) -> float:
	try:
		return float(value or 0)
	except (TypeError, ValueError):
		return 0.0


def _get(row, key):
	if isinstance(row, dict):
		return row.get(key)
	return getattr(row, key, None)


def find_rate(rates, distance: float, subtotal: float):
	"""First enabled row whose distance band and subtotal band contain the order.

	Distance From and Distance To are inclusive; Distance To 0 means no limit.
	Order Subtotal From is inclusive; Order Subtotal To is exclusive; 0 means no limit.
	"""
	for row in rates or []:
		if not int(_get(row, "enabled") or 0):
			continue
		d_from, d_to = _flt(_get(row, "distance_from_km")), _flt(_get(row, "distance_to_km"))
		o_from, o_to = _flt(_get(row, "order_from")), _flt(_get(row, "order_to"))
		if distance + 1e-9 < d_from:
			continue
		if d_to and distance - 1e-9 > d_to:
			continue
		if subtotal + 1e-9 < o_from:
			continue
		if o_to and subtotal >= o_to - 1e-9:
			continue
		return row
	return None


def price_for(rates, distance: float | None, subtotal: float, handling_fee: float = 0, outside_action: str = "Use fallback rate", outside_rate: float = 0) -> dict:
	"""Return {"available", "amount", "free", "distance_km", "outside", "row"}."""
	handling_fee = _flt(handling_fee)
	row = find_rate(rates, distance, subtotal) if distance is not None else None
	if row is None:
		if (outside_action or "Use fallback rate") == "Shipping not available":
			return {"available": False, "amount": 0.0, "free": False, "distance_km": distance, "outside": True, "row": None}
		amount = _flt(outside_rate) + handling_fee
		return {"available": True, "amount": round(amount, 2), "free": False, "distance_km": distance, "outside": True, "row": None}
	free_over = _flt(_get(row, "free_over"))
	free = bool(free_over) and subtotal + 1e-9 >= free_over
	base = 0.0 if free else _flt(_get(row, "rate"))
	amount = base + handling_fee
	return {
		"available": True,
		"amount": round(amount, 2),
		"free": free and not handling_fee,
		"distance_km": distance,
		"outside": False,
		"row": row,
	}


# First letter of a postal code -> province. X is split between NT and NU below.
FSA_PROVINCE = {
	"A": "NL", "B": "NS", "C": "PE", "E": "NB", "G": "QC", "H": "QC", "J": "QC",
	"K": "ON", "L": "ON", "M": "ON", "N": "ON", "P": "ON", "R": "MB", "S": "SK",
	"T": "AB", "V": "BC", "Y": "YT", "X": "NT",
}
NUNAVUT_FSAS = {"X0A", "X0B", "X0C"}

WEIGHT_TO_KG = {
	"kg": 1.0, "kilogram": 1.0, "g": 0.001, "gram": 0.001, "lb": 0.45359237, "pound": 0.45359237,
	"oz": 0.028349523, "ounce": 0.028349523,
}


def province_from_postal(postal_code: str | None) -> str | None:
	fsa = fsa_of(postal_code)
	if not fsa:
		return None
	if fsa in NUNAVUT_FSAS:
		return "NU"
	return FSA_PROVINCE.get(fsa[0])


def normalize_province(province: str | None) -> str | None:
	if not province:
		return None
	p = province.strip()
	if len(p) == 2:
		return p.upper()
	names = {
		"alberta": "AB", "british columbia": "BC", "manitoba": "MB", "new brunswick": "NB",
		"newfoundland and labrador": "NL", "nova scotia": "NS", "northwest territories": "NT",
		"nunavut": "NU", "ontario": "ON", "prince edward island": "PE", "quebec": "QC",
		"saskatchewan": "SK", "yukon": "YT",
	}
	return names.get(p.lower())


def to_kg(weight, uom: str | None) -> float:
	w = _flt(weight)
	if not w:
		return 0.0
	factor = WEIGHT_TO_KG.get((uom or "kg").strip().lower())
	return w * factor if factor else w


def package_weight_kg(lines, default_item_weight_kg: float, default_package_weight_kg: float) -> float:
	"""lines: iterable of (qty, weight_per_unit, weight_uom). Items without weight use the default item weight."""
	total = 0.0
	for qty, weight, uom in lines:
		w = to_kg(weight, uom)
		if w <= 0:
			w = _flt(default_item_weight_kg)
		if w <= 0:
			w = 0.5
		total += w * _flt(qty)
	return round(total + _flt(default_package_weight_kg), 3)


def _postal_list_match(postal_code: str | None, listing: str | None) -> bool:
	code = re.sub(r"\s+", "", postal_code or "").upper()
	if not code:
		return False
	for part in re.split(r"[,;\n]+", listing or ""):
		prefix = re.sub(r"\s+", "", part).upper()
		if prefix and code.startswith(prefix):
			return True
	return False


def rate_applies(row, *, distance: float | None, subtotal: float, weight_kg: float, postal_code: str | None) -> bool:
	"""Whether a non-carrier rate row is eligible for this order."""
	if not int(_get(row, "enabled") or 0):
		return False
	kind = _get(row, "rate_type") or "Distance bands"
	o_from, o_to = _flt(_get(row, "order_from")), _flt(_get(row, "order_to"))
	if kind in ("Distance bands", "Order amount bands"):
		if subtotal + 1e-9 < o_from:
			return False
		if o_to and subtotal >= o_to - 1e-9:
			return False
	if kind == "Distance bands":
		if distance is None:
			return False
		d_from, d_to = _flt(_get(row, "distance_from_km")), _flt(_get(row, "distance_to_km"))
		if distance + 1e-9 < d_from:
			return False
		if d_to and distance - 1e-9 > d_to:
			return False
	if kind == "Weight bands":
		w_from, w_to = _flt(_get(row, "weight_from_kg")), _flt(_get(row, "weight_to_kg"))
		if weight_kg + 1e-9 < w_from:
			return False
		if w_to and weight_kg - 1e-9 > w_to:
			return False
	if kind == "Local delivery":
		minimum = _flt(_get(row, "minimum_order"))
		if minimum and subtotal + 1e-9 < minimum:
			return False
		radius = _flt(_get(row, "local_radius_km"))
		in_radius = bool(radius) and distance is not None and distance <= radius + 1e-9
		in_list = _postal_list_match(postal_code, _get(row, "local_postal_codes"))
		if not (in_radius or in_list):
			return False
	return True


def rate_price(row, subtotal: float, handling_fee: float = 0) -> tuple[float, bool]:
	free_over = _flt(_get(row, "free_over"))
	free = bool(free_over) and subtotal + 1e-9 >= free_over
	base = 0.0 if free else _flt(_get(row, "rate"))
	amount = round(base + _flt(handling_fee), 2)
	return amount, free and not _flt(handling_fee)


def cart_lines_for_weight(cart) -> list[tuple[float, float, str | None]]:
	import frappe

	from retail_store.webshop import cart as cart_api

	out = []
	for row in cart_api.cart_items(cart) if cart else []:
		code = row.get("item_code")
		info = frappe.db.get_value("Item", code, ["weight_per_unit", "weight_uom"], as_dict=True) or {}
		out.append((_flt(row.get("qty")), _flt(info.get("weight_per_unit")), info.get("weight_uom")))
	return out


def _canada_post_ready(s) -> bool:
	from frappe.utils import cint

	if not cint(s.get("canada_post_enabled")) or not s.get("canada_post_username"):
		return False
	try:
		return bool(s.get_password("canada_post_password", raise_exception=False))
	except Exception:
		return False


def _canada_post_options(s, row, origin, postal_code, weight_kg, subtotal, handling_fee) -> list[dict]:
	import frappe

	from retail_store.webshop import canada_post

	if not _canada_post_ready(s):
		return []
	codes = [c.strip() for c in (_get(row, "carrier_services") or "").split(",") if c.strip()]
	cache_key = "webshop_cp_rates:" + "|".join(
		[
			re.sub(r"\s+", "", origin or "").upper(),
			re.sub(r"\s+", "", postal_code or "").upper(),
			f"{weight_kg:.3f}",
			s.get("canada_post_environment") or "Development",
			",".join(codes),
		]
	)
	quotes = frappe.cache.get_value(cache_key)
	if quotes is None:
		try:
			quotes = canada_post.get_rates(
				username=s.get("canada_post_username"),
				password=s.get_password("canada_post_password"),
				environment=s.get("canada_post_environment") or "Development",
				origin_postal=origin,
				destination_postal=postal_code,
				weight_kg=weight_kg,
				length_cm=_flt(s.get("box_length_cm")),
				width_cm=_flt(s.get("box_width_cm")),
				height_cm=_flt(s.get("box_height_cm")),
				customer_number=s.get("canada_post_customer_number"),
				contract_number=s.get("canada_post_contract_number"),
				service_codes=codes or None,
			)
			frappe.cache.set_value(cache_key, quotes, expires_in_sec=900)
		except Exception as e:
			frappe.log_error(title="Canada Post rates unavailable", message=f"{type(e).__name__}: {e}")
			return []
	markup_pct = _flt(_get(row, "carrier_markup_percent"))
	markup_amt = _flt(_get(row, "carrier_markup_amount"))
	free_over = _flt(_get(row, "free_over"))
	out = []
	for q in quotes or []:
		price = _flt(q.get("price")) * (1 + markup_pct / 100.0) + markup_amt
		free = bool(free_over) and subtotal + 1e-9 >= free_over
		amount = round((0.0 if free else price) + _flt(handling_fee), 2)
		days = q.get("transit_days")
		plural = "s" if days != 1 else ""
		transit = _get(row, "transit_time") or (f"{days} business day{plural}" if days else None)
		out.append(
			{
				"id": f"cp:{_get(row, 'name')}:{q.get('service_code')}",
				"label": q.get("service_name") or _get(row, "service_name") or "Canada Post",
				"amount": amount,
				"free": free and not _flt(handling_fee),
				"transit_time": transit,
				"available": True,
			}
		)
	return out


def zone_for_province(province: str | None) -> str | None:
	import frappe

	if not province or not frappe.db.exists("DocType", "Webshop Shipping Zone"):
		return None
	rows = frappe.get_all(
		"Webshop Shipping Zone Province",
		filters={"province": province, "parenttype": "Webshop Shipping Zone"},
		pluck="parent",
	)
	enabled = [z for z in rows if frappe.db.get_value("Webshop Shipping Zone", z, "enabled")]
	return sorted(enabled)[0] if enabled else None


US_ZIP_RE = re.compile(r"^[0-9]{5}(?:-[0-9]{4})?$")


def normalize_country(country: str | None) -> str | None:
	"""Canada when empty; otherwise Canada, United States, or None if unsupported."""
	c = (country or "").strip().lower()
	if c in ("", "canada", "ca", "can"):
		return "Canada"
	if c in ("united states", "united states of america", "us", "usa"):
		return "United States"
	return None


def zone_countries(value: str | None) -> list[str]:
	out = []
	for part in re.split(r"[,;\n]+", value or ""):
		part = part.strip()
		if part:
			out.append(normalize_country(part) or part.upper())
	return out


def zones_for_destination(province: str | None, country: str = "Canada") -> list[str]:
	"""Every enabled zone covering the destination. Zones, such as a country-wide one, may overlap."""
	import frappe

	if not frappe.db.exists("DocType", "Webshop Shipping Zone"):
		return []
	zones = frappe.get_all("Webshop Shipping Zone", filters={"enabled": 1}, fields=["name", "countries"], order_by="name")
	if country != "Canada":
		return [z.name for z in zones if country in zone_countries(z.countries)]
	if not province:
		return []
	parents = set(
		frappe.get_all(
			"Webshop Shipping Zone Province",
			filters={"province": province, "parenttype": "Webshop Shipping Zone"},
			pluck="parent",
		)
	)
	return [z.name for z in zones if z.name in parents or "Canada" in zone_countries(z.countries)]


def quote_shipping_options(
	postal_code: str | None, province: str | None, subtotal: float, cart=None, country: str | None = None
) -> list[dict]:
	"""Every eligible shipping option for this destination, cheapest first. Empty when shipping is off."""
	import frappe
	from frappe.utils import cint, fmt_money

	if not frappe.db.exists("DocType", "Webshop Shipping Settings"):
		return []
	s = frappe.get_cached_doc("Webshop Shipping Settings")
	if not cint(s.enable_shipping):
		return []
	country = normalize_country(country)
	if not country:
		return []
	is_us = country == "United States"
	valid_code = bool(US_ZIP_RE.match((postal_code or "").strip())) if is_us else bool(fsa_of(postal_code))
	if not valid_code:
		note = "Enter your postal code to see the shipping options"
		if is_us:
			if (postal_code or "").strip():
				note = "Enter a valid US ZIP code, like 98101 or 98101-1234"
			else:
				note = "Enter your ZIP code to see the shipping options"
		return [
			{
				"id": "shipping",
				"label": s.shipping_label or "Shipping",
				"amount": 0.0,
				"available": False,
				"pending": True,
				"note": note,
			}
		]

	from retail_store.webshop.shipping_setup import store_postal_code

	origin = s.origin_postal_code or store_postal_code(s.origin_store)
	distance = None if is_us else distance_km(origin, postal_code)
	prov = province if is_us else (province_from_postal(postal_code) or normalize_province(province))
	zones = zones_for_destination(prov, country)
	zone = zones[0] if zones else None
	subtotal = _flt(subtotal)
	handling = _flt(s.handling_fee)
	weight = None

	options = []
	for row in s.rates or []:
		if not cint(row.enabled):
			continue
		if row.get("zone") and row.get("zone") not in zones:
			continue
		# Rates without a zone are Canadian rates.
		if not row.get("zone") and country != "Canada":
			continue
		kind = row.get("rate_type") or "Distance bands"
		if kind in ("Canada Post", "Weight bands") and weight is None:
			weight = package_weight_kg(
				cart_lines_for_weight(cart), s.get("default_item_weight_kg"), s.get("default_package_weight_kg")
			)
		if kind == "Canada Post":
			options.extend(_canada_post_options(s, row, origin, postal_code, weight, subtotal, handling))
			continue
		if not rate_applies(row, distance=distance, subtotal=subtotal, weight_kg=weight or 0, postal_code=postal_code):
			continue
		amount, free = rate_price(row, subtotal, handling)
		options.append(
			{
				"id": f"rate:{row.name}",
				"rate_zone": row.get("zone"),
				"label": row.get("service_name") or s.shipping_label or "Shipping",
				"amount": amount,
				"free": free,
				"transit_time": row.get("transit_time") or None,
				"available": True,
			}
		)

	if not options:
		if is_us or (s.outside_area_action or "Use fallback rate") == "Shipping not available":
			return [
				{
					"id": "shipping",
					"label": s.shipping_label or "Shipping",
					"amount": 0.0,
					"available": False,
					"note": "Shipping is not available to this postal code. Choose pick up in store.",
				}
			]
		options.append(
			{
				"id": "shipping",
				"label": s.shipping_label or "Shipping",
				"amount": round(_flt(s.outside_area_rate) + handling, 2),
				"available": True,
				"outside": True,
			}
		)

	options.sort(key=lambda o: (o["amount"], o["label"]))
	for i, o in enumerate(options):
		notes = []
		if o.get("transit_time"):
			notes.append(o["transit_time"])
		if o["amount"] == 0:
			notes.append("Free")
		o["note"] = " · ".join(notes) or None
		o["formatted_amount"] = fmt_money(o["amount"], currency="CAD")
		o["distance_km"] = round(distance, 1) if distance is not None else None
		o["zone"] = o.pop("rate_zone", None) or zone
		o["cheapest"] = i == 0
	return options


def quote_shipping(postal_code: str | None, subtotal: float) -> dict:
	"""Kept for callers that expect one shipping option: the cheapest eligible one."""
	options = quote_shipping_options(postal_code, None, subtotal)
	if not options:
		return {"enabled": False, "available": False}
	first = dict(options[0])
	first["enabled"] = True
	return first
