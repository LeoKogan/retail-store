import unittest

from retail_store.webshop import shipping


RATES = [
	{"enabled": 1, "distance_from_km": 0, "distance_to_km": 30, "order_from": 0, "order_to": 0, "rate": 8, "free_over": 75},
	{"enabled": 1, "distance_from_km": 30.01, "distance_to_km": 400, "order_from": 0, "order_to": 0, "rate": 12, "free_over": 100},
	{"enabled": 1, "distance_from_km": 400.01, "distance_to_km": 1500, "order_from": 0, "order_to": 0, "rate": 16, "free_over": 150},
	{"enabled": 1, "distance_from_km": 1500.01, "distance_to_km": 0, "order_from": 0, "order_to": 0, "rate": 22, "free_over": 200},
	{"enabled": 0, "distance_from_km": 0, "distance_to_km": 0, "order_from": 0, "order_to": 0, "rate": 99, "free_over": 0},
]


class TestWebshopShipping(unittest.TestCase):
	def test_fsa(self):
		self.assertEqual(shipping.fsa_of("t2p 1j9"), "T2P")
		self.assertEqual(shipping.fsa_of("T5J"), "T5J")
		self.assertIsNone(shipping.fsa_of("12345"))
		self.assertIsNone(shipping.fsa_of("D2P 1J9"))
		self.assertIsNone(shipping.fsa_of(""))

	def test_distances_from_cfm_west(self):
		origin = "T3B 5X4"
		calgary = shipping.distance_km(origin, "T2P 1J9")
		edmonton = shipping.distance_km(origin, "T5J 0N3")
		vancouver = shipping.distance_km(origin, "V6B 1A1")
		toronto = shipping.distance_km(origin, "M5V 2T6")
		self.assertLess(calgary, 30)
		self.assertTrue(30 < edmonton < 400, edmonton)
		self.assertTrue(400 < vancouver < 1500, vancouver)
		self.assertGreater(toronto, 1500)
		self.assertAlmostEqual(shipping.distance_km(origin, origin), 0.0, places=6)

	def test_unknown_fsa(self):
		self.assertIsNone(shipping.distance_km("T3B 5X4", "T9Z 1A1") if "T9Z" not in shipping.load_centroids() else None)

	def test_rate_bands(self):
		self.assertEqual(shipping.price_for(RATES, 10, 20)["amount"], 8)
		self.assertEqual(shipping.price_for(RATES, 280, 20)["amount"], 12)
		self.assertEqual(shipping.price_for(RATES, 680, 20)["amount"], 16)
		self.assertEqual(shipping.price_for(RATES, 2700, 20)["amount"], 22)

	def test_free_over(self):
		self.assertEqual(shipping.price_for(RATES, 10, 75)["amount"], 0)
		self.assertTrue(shipping.price_for(RATES, 10, 75)["free"])
		self.assertEqual(shipping.price_for(RATES, 10, 74.99)["amount"], 8)
		self.assertEqual(shipping.price_for(RATES, 280, 100)["amount"], 0)
		self.assertEqual(shipping.price_for(RATES, 2700, 150)["amount"], 22)

	def test_handling_fee_applies_to_free_shipping(self):
		self.assertEqual(shipping.price_for(RATES, 10, 80, handling_fee=2)["amount"], 2)
		self.assertEqual(shipping.price_for(RATES, 10, 20, handling_fee=2)["amount"], 10)

	def test_amount_bands(self):
		rates = [
			{"enabled": 1, "distance_from_km": 0, "distance_to_km": 0, "order_from": 0, "order_to": 50, "rate": 10},
			{"enabled": 1, "distance_from_km": 0, "distance_to_km": 0, "order_from": 50, "order_to": 0, "rate": 5},
		]
		self.assertEqual(shipping.price_for(rates, 100, 49.99)["amount"], 10)
		self.assertEqual(shipping.price_for(rates, 100, 50)["amount"], 5)

	def test_outside_area(self):
		fallback = shipping.price_for(RATES, None, 20, outside_action="Use fallback rate", outside_rate=25)
		self.assertTrue(fallback["available"])
		self.assertEqual(fallback["amount"], 25)
		blocked = shipping.price_for([], 10, 20, outside_action="Shipping not available")
		self.assertFalse(blocked["available"])
		gap = shipping.price_for(RATES[:1], 500, 20, outside_action="Use fallback rate", outside_rate=25)
		self.assertTrue(gap["outside"])
		self.assertEqual(gap["amount"], 25)
