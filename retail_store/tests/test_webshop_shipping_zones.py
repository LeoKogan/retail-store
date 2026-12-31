import base64
import unittest
import urllib.error
from io import BytesIO

from retail_store.webshop import canada_post, shipping


RESPONSE = b"""<?xml version="1.0" encoding="UTF-8"?>
<price-quotes xmlns="http://www.canadapost.ca/ws/ship/rate-v4">
  <price-quote>
    <service-code>DOM.RP</service-code>
    <service-name>Regular Parcel</service-name>
    <price-details>
      <base>12.34</base>
      <adjustments><adjustment><adjustment-code>FUELSC</adjustment-code><adjustment-cost>1.11</adjustment-cost></adjustment></adjustments>
      <due>14.12</due>
    </price-details>
    <service-standard><expected-transit-time>6</expected-transit-time></service-standard>
  </price-quote>
  <price-quote>
    <service-code>DOM.XP</service-code>
    <service-name>Xpresspost</service-name>
    <price-details><base>25.00</base><due>26.25</due></price-details>
    <service-standard><expected-transit-time>2</expected-transit-time></service-standard>
  </price-quote>
</price-quotes>
"""

ERROR = b"""<?xml version="1.0" encoding="UTF-8"?>
<messages xmlns="http://www.canadapost.ca/ws/messages">
  <message><code>Server</code><description>Rejected by SLM Monitor</description></message>
</messages>
"""


class FakeResponse:
	def __init__(self, data):
		self.data = data

	def read(self):
		return self.data

	def __enter__(self):
		return self

	def __exit__(self, *a):
		return False


class TestCanadaPost(unittest.TestCase):
	def test_request_xml(self):
		xml = canada_post.build_request_xml("T3B 5X4", "m5v 2t6", 1.2345, 30, 20, 15, "0001234567", "0043210987")
		self.assertIn("<origin-postal-code>T3B5X4</origin-postal-code>", xml)
		self.assertIn("<postal-code>M5V2T6</postal-code>", xml)
		self.assertIn("<weight>1.234</weight>", xml)
		self.assertIn("<length>30.0</length><width>20.0</width><height>15.0</height>", xml)
		self.assertIn("<customer-number>0001234567</customer-number>", xml)
		self.assertIn("<contract-id>0043210987</contract-id>", xml)
		no_customer = canada_post.build_request_xml("T3B5X4", "M5V2T6", 1, contract_number="123")
		self.assertNotIn("contract-id", no_customer)

	def test_parse_response(self):
		rates = canada_post.parse_rates_xml(RESPONSE)
		self.assertEqual([r["service_code"] for r in rates], ["DOM.RP", "DOM.XP"])
		self.assertAlmostEqual(rates[0]["price"], 13.45)
		self.assertEqual(rates[0]["transit_days"], 6)
		self.assertEqual(rates[1]["service_name"], "Xpresspost")
		self.assertAlmostEqual(rates[1]["price"], 25.00)

	def test_parse_error(self):
		with self.assertRaises(ValueError):
			canada_post.parse_rates_xml(ERROR)

	def test_get_rates_call(self):
		seen = {}

		def opener(req, timeout=None):
			seen["url"] = req.full_url
			seen["headers"] = {k.lower(): v for k, v in req.header_items()}
			seen["body"] = req.data.decode()
			seen["timeout"] = timeout
			return FakeResponse(RESPONSE)

		rates = canada_post.get_rates(
			username="user1",
			password="secret",
			environment="Development",
			origin_postal="T3B 5X4",
			destination_postal="T5J 2N2",
			weight_kg=0.6,
			opener=opener,
		)
		self.assertEqual(seen["url"], "https://ct.soa-gw.canadapost.ca/rs/ship/price")
		self.assertEqual(seen["headers"]["accept"], "application/vnd.cpc.ship.rate-v4+xml")
		self.assertEqual(seen["headers"]["authorization"], "Basic " + base64.b64encode(b"user1:secret").decode())
		self.assertIn("<postal-code>T5J2N2</postal-code>", seen["body"])
		self.assertEqual(len(rates), 2)

	def test_production_endpoint_and_http_error(self):
		def opener(req, timeout=None):
			self.assertEqual(req.full_url, "https://soa-gw.canadapost.ca/rs/ship/price")
			raise urllib.error.HTTPError(req.full_url, 400, "Bad Request", {}, BytesIO(ERROR))

		with self.assertRaises(ValueError):
			canada_post.get_rates(
				username="u", password="p", environment="Production",
				origin_postal="T3B5X4", destination_postal="T5J2N2", weight_kg=1, opener=opener,
			)


class TestZonesAndRateTypes(unittest.TestCase):
	def test_province_from_postal(self):
		self.assertEqual(shipping.province_from_postal("T2P 1J9"), "AB")
		self.assertEqual(shipping.province_from_postal("T5J"), "AB")
		self.assertEqual(shipping.province_from_postal("V6B 1A1"), "BC")
		self.assertEqual(shipping.province_from_postal("M5V 2T6"), "ON")
		self.assertEqual(shipping.province_from_postal("B3H 1A1"), "NS")
		self.assertEqual(shipping.province_from_postal("X1A 1A1"), "NT")
		self.assertEqual(shipping.province_from_postal("X0A 0A0"), "NU")
		self.assertIsNone(shipping.province_from_postal("123"))

	def test_weight(self):
		lines = [(2, 500, "Gram"), (1, 0, None), (1, 1, "Pound")]
		# 2*0.5 + 1*0.5 default + 0.4536 + 0.1 package
		self.assertAlmostEqual(shipping.package_weight_kg(lines, 0.5, 0.1), 2.0536, places=3)

	def test_rate_types(self):
		flat = {"enabled": 1, "rate_type": "Flat", "rate": 10}
		self.assertTrue(shipping.rate_applies(flat, distance=None, subtotal=5, weight_kg=0, postal_code="M5V2T6"))
		amount = {"enabled": 1, "rate_type": "Order amount bands", "order_from": 50, "order_to": 100}
		self.assertFalse(shipping.rate_applies(amount, distance=None, subtotal=49, weight_kg=0, postal_code=None))
		self.assertTrue(shipping.rate_applies(amount, distance=None, subtotal=50, weight_kg=0, postal_code=None))
		self.assertFalse(shipping.rate_applies(amount, distance=None, subtotal=100, weight_kg=0, postal_code=None))
		weight = {"enabled": 1, "rate_type": "Weight bands", "weight_from_kg": 1, "weight_to_kg": 2}
		self.assertTrue(shipping.rate_applies(weight, distance=None, subtotal=0, weight_kg=2, postal_code=None))
		self.assertFalse(shipping.rate_applies(weight, distance=None, subtotal=0, weight_kg=2.5, postal_code=None))
		local = {"enabled": 1, "rate_type": "Local delivery", "minimum_order": 25, "local_radius_km": 25, "local_postal_codes": "T3"}
		self.assertFalse(shipping.rate_applies(local, distance=5, subtotal=20, weight_kg=0, postal_code="T2P1J9"))
		self.assertTrue(shipping.rate_applies(local, distance=5, subtotal=30, weight_kg=0, postal_code="T2P1J9"))
		self.assertTrue(shipping.rate_applies(local, distance=40, subtotal=30, weight_kg=0, postal_code="T3B 5X4"))
		self.assertFalse(shipping.rate_applies(local, distance=40, subtotal=30, weight_kg=0, postal_code="T2P1J9"))

	def test_free_over_per_option(self):
		row = {"rate": 15, "free_over": 150}
		self.assertEqual(shipping.rate_price(row, 149.99), (15, False))
		self.assertEqual(shipping.rate_price(row, 150), (0.0, True))
		self.assertEqual(shipping.rate_price(row, 150, handling_fee=2), (2, False))

	def test_distance_band_still_matches(self):
		row = {"enabled": 1, "distance_from_km": 0, "distance_to_km": 30, "rate": 8}
		self.assertTrue(shipping.rate_applies(row, distance=9.5, subtotal=1, weight_kg=0, postal_code="T2P1J9"))
		self.assertFalse(shipping.rate_applies(row, distance=276.8, subtotal=1, weight_kg=0, postal_code="T5J2N2"))
