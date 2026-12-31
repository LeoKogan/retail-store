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

# Postal codes of the stores that can ship. Lake Bonavista uses the warehouse address.
ORIGIN_POSTAL_CODES = {
	"CFM West": "T3B 5X4",
	"Lake Bonavista": "T2J 2K1",
}

POSTAL_RE = re.compile(r"^[ABCEGHJ-NPRSTVXY]\d[ABCEGHJ-NPRSTV-Z](?:[ ]?\d[ABCEGHJ-NPRSTV-Z]\d)?$", re.I)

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


def quote_shipping(postal_code: str | None, subtotal: float) -> dict:
	"""Shipping quote for a destination postal code, from Webshop Shipping Settings."""
	import frappe
	from frappe.utils import cint, fmt_money

	if not frappe.db.exists("DocType", "Webshop Shipping Settings"):
		return {"enabled": False, "available": False}
	s = frappe.get_cached_doc("Webshop Shipping Settings")
	if not cint(s.enable_shipping):
		return {"enabled": False, "available": False}
	label = s.shipping_label or "Shipping"
	currency = "CAD"
	result = {"enabled": True, "id": "shipping", "label": label}
	if not fsa_of(postal_code):
		result.update({"available": False, "pending": True, "amount": 0.0, "note": "Enter your postal code to see the shipping price"})
		return result
	origin = s.origin_postal_code or ORIGIN_POSTAL_CODES.get(s.origin_store or "CFM West", "T3B 5X4")
	distance = distance_km(origin, postal_code)
	priced = price_for(
		s.rates,
		distance,
		_flt(subtotal),
		handling_fee=s.handling_fee,
		outside_action=s.outside_area_action,
		outside_rate=s.outside_area_rate,
	)
	result.update(
		{
			"available": priced["available"],
			"amount": priced["amount"],
			"distance_km": round(distance, 1) if distance is not None else None,
			"outside": priced["outside"],
			"formatted_amount": fmt_money(priced["amount"], currency=currency),
		}
	)
	if not priced["available"]:
		result["note"] = "Shipping is not available to this postal code. Choose pick up in store."
	elif priced["amount"] == 0:
		result["note"] = "Free"
	return result
