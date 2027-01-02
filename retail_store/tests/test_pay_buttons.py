"""Offline tests: which payment methods get a button on the web register's Pay screen."""

import unittest

from retail_store.pos.pay_buttons import arrange, is_cheque

PROFILE = [
	"Cash", "Helcim", "Store Credit", "Gift Card", "Loyalty Points", "Online", "Stripe (Online)",
	"Other Payment Method", "Cash Rounding", "Exchange Clearing", "Helcim Card",
]
ACCEPTED = {"Cash", "Store Credit", "Gift Card"}


def modes(card=None, names=PROFILE, hidden=()):
	return [
		{"mode_of_payment": n, "accepted": n in ACCEPTED or n == card, "is_card": n == card, "hidden": n in hidden}
		for n in names
	]


def shown(rows):
	return [row["mode_of_payment"] for row in rows if not row["hidden"]]


class PayButtonsTest(unittest.TestCase):
	def test_only_methods_a_cashier_picks_are_shown(self):
		rows = arrange(modes(card="Helcim"), "Helcim")
		self.assertEqual(shown(rows), ["Cash", "Helcim", "Store Credit", "Gift Card", "Other Payment Method"])
		self.assertFalse(any(row["card_off"] for row in rows))

	def test_the_one_helcim_button_is_the_method_that_charges(self):
		rows = arrange(modes(card="Helcim Card"), "Helcim Card")
		self.assertNotIn("Helcim", shown(rows))
		self.assertEqual(shown(rows)[:2], ["Cash", "Helcim Card"])
		button = next(row for row in rows if row["mode_of_payment"] == "Helcim Card")
		self.assertEqual((button["hidden"], button["label"], button["card_off"]), (False, "Helcim", False))

	def test_helcim_turned_off_keeps_one_button_that_explains(self):
		for chosen, expected in (("Helcim Card", "Helcim Card"), (None, "Helcim"), ("Visa", "Helcim")):
			rows = arrange(modes(), chosen)
			off = [row["mode_of_payment"] for row in rows if row["card_off"]]
			self.assertEqual(off, [expected])
			self.assertEqual([name for name in shown(rows) if "Helcim" in name], [expected])

	def test_another_card_method_replaces_the_helcim_buttons(self):
		rows = arrange(modes(card="Visa", names=[*PROFILE, "Visa"]), "Visa")
		self.assertIn("Visa", shown(rows))
		self.assertFalse([name for name in shown(rows) if "Helcim" in name])

	def test_an_accepted_method_keeps_its_button_and_a_hidden_one_stays_hidden(self):
		rows = arrange(modes(card="Online Card", names=["Cash", "Online Card"], hidden=("Cash",)), "Online Card")
		self.assertEqual(shown(rows), ["Online Card"])

	def test_cheques_never_get_a_button(self):
		names = ["Cash", "Cheque", "Checks"]
		rows = [{"mode_of_payment": n, "accepted": True, "is_card": False, "hidden": False} for n in names]
		self.assertEqual(shown(arrange(rows)), ["Cash"])
		self.assertFalse(is_cheque("Checkout"))

	def test_no_helcim_method_means_no_helcim_button(self):
		self.assertEqual(shown(arrange(modes(names=["Cash", "Gift Card"]))), ["Cash", "Gift Card"])
