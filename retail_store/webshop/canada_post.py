"""Canada Post live rates for the online shop (REST Get Rates).

Docs: https://www.canadapost-postescanada.ca/info/mc/business/productsservices/developers/services/rating/getrates/default.jsf
POST https://ct.soa-gw.canadapost.ca/rs/ship/price (development)
POST https://soa-gw.canadapost.ca/rs/ship/price (production)

Credentials live only in Webshop Shipping Settings (password field). Nothing
here logs or returns them. If the call fails, the caller hides the option.
"""

from __future__ import annotations

import base64
import re
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from xml.sax.saxutils import escape

ENDPOINTS = {
	"Development": "https://ct.soa-gw.canadapost.ca/rs/ship/price",
	"Production": "https://soa-gw.canadapost.ca/rs/ship/price",
}
MEDIA_TYPE = "application/vnd.cpc.ship.rate-v4+xml"
NAMESPACE = "http://www.canadapost.ca/ws/ship/rate-v4"
TIMEOUT_SECONDS = 8


def _postal(code: str | None) -> str:
	return re.sub(r"\s+", "", code or "").upper()


def build_request_xml(
	origin_postal: str,
	destination_postal: str,
	weight_kg: float,
	length_cm: float = 0,
	width_cm: float = 0,
	height_cm: float = 0,
	customer_number: str | None = None,
	contract_number: str | None = None,
	service_codes: list[str] | None = None,
) -> str:
	parts = [f'<?xml version="1.0" encoding="utf-8"?><mailing-scenario xmlns="{NAMESPACE}">']
	if customer_number:
		parts.append(f"<customer-number>{escape(customer_number.strip())}</customer-number>")
		if contract_number:
			parts.append(f"<contract-id>{escape(contract_number.strip())}</contract-id>")
	parts.append("<parcel-characteristics>")
	parts.append(f"<weight>{max(float(weight_kg or 0), 0.001):.3f}</weight>")
	dims = sorted([float(length_cm or 0), float(width_cm or 0), float(height_cm or 0)], reverse=True)
	if all(d > 0 for d in dims):
		parts.append(
			f"<dimensions><length>{dims[0]:.1f}</length><width>{dims[1]:.1f}</width><height>{dims[2]:.1f}</height></dimensions>"
		)
	parts.append("</parcel-characteristics>")
	if service_codes:
		parts.append("<services>" + "".join(f"<service-code>{escape(c.strip())}</service-code>" for c in service_codes if c.strip()) + "</services>")
	parts.append(f"<origin-postal-code>{escape(_postal(origin_postal))}</origin-postal-code>")
	parts.append(f"<destination><domestic><postal-code>{escape(_postal(destination_postal))}</postal-code></domestic></destination>")
	parts.append("</mailing-scenario>")
	return "".join(parts)


def _local(tag: str) -> str:
	return tag.rsplit("}", 1)[-1]


def _child(el, name):
	for c in el:
		if _local(c.tag) == name:
			return c
	return None


def _text(el, name) -> str | None:
	c = _child(el, name) if el is not None else None
	return c.text.strip() if c is not None and c.text else None


def _num(value) -> float:
	try:
		return float(value or 0)
	except (TypeError, ValueError):
		return 0.0


def parse_rates_xml(xml_text: str | bytes) -> list[dict]:
	"""Return [{"service_code", "service_name", "price", "transit_days"}] from a Get Rates response.

	price is the amount before taxes: base plus adjustments (fuel surcharge, discounts).
	Raises ValueError for an error response.
	"""
	root = ET.fromstring(xml_text)
	if _local(root.tag) == "messages":
		msgs = []
		for m in root:
			code = _text(m, "code")
			desc = _text(m, "description")
			msgs.append(f"{code}: {desc}" if code else str(desc))
		raise ValueError("Canada Post error: " + "; ".join(msgs))
	out = []
	for quote in root.iter():
		if _local(quote.tag) != "price-quote":
			continue
		details = _child(quote, "price-details")
		price = _num(_text(details, "base"))
		adjustments = _child(details, "adjustments") if details is not None else None
		if adjustments is not None:
			for adj in adjustments:
				if _local(adj.tag) == "adjustment":
					price += _num(_text(adj, "adjustment-cost"))
		standard = _child(quote, "service-standard")
		transit = _text(standard, "expected-transit-time")
		out.append(
			{
				"service_code": _text(quote, "service-code"),
				"service_name": _text(quote, "service-name") or _text(quote, "service-code"),
				"price": round(price, 2),
				"transit_days": int(transit) if transit and transit.isdigit() else None,
			}
		)
	return out


def get_rates(
	*,
	username: str,
	password: str,
	environment: str,
	origin_postal: str,
	destination_postal: str,
	weight_kg: float,
	length_cm: float = 0,
	width_cm: float = 0,
	height_cm: float = 0,
	customer_number: str | None = None,
	contract_number: str | None = None,
	service_codes: list[str] | None = None,
	opener=None,
) -> list[dict]:
	url = ENDPOINTS.get(environment or "Development", ENDPOINTS["Development"])
	body = build_request_xml(
		origin_postal,
		destination_postal,
		weight_kg,
		length_cm,
		width_cm,
		height_cm,
		customer_number,
		contract_number,
		service_codes,
	).encode("utf-8")
	token = base64.b64encode(f"{username}:{password}".encode("utf-8")).decode("ascii")
	req = urllib.request.Request(
		url,
		data=body,
		method="POST",
		headers={
			"Accept": MEDIA_TYPE,
			"Content-Type": MEDIA_TYPE,
			"Authorization": "Basic " + token,
			"Accept-language": "en-CA",
		},
	)
	open_fn = opener or urllib.request.urlopen
	try:
		with open_fn(req, timeout=TIMEOUT_SECONDS) as resp:
			data = resp.read()
	except urllib.error.HTTPError as e:
		data = e.read()
		try:
			parse_rates_xml(data)
		except ValueError:
			raise
		except Exception:
			pass
		raise ValueError(f"Canada Post HTTP {e.code}")
	return parse_rates_xml(data)
