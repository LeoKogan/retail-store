"""Which payment methods of a register get a button on the web register's Pay screen.

A POS Profile also lists methods that nobody picks at the till: the register uses them by itself,
they have a button of their own, or they belong to the online shop. They stay on the profile, for
rounding, exchanges, past sales and the closing. This only decides what the Pay screen shows.

No frappe here, so the rules can be tested without a site.
"""

from __future__ import annotations

import re

# Used by the register itself.
BOOKKEEPING = ("cash rounding", "exchange clearing")
ONLINE_WORDS = {"online", "stripe"}
CHEQUE_WORDS = {"cheque", "cheques", "check", "checks"}


def _clean(name) -> str:
	return (name or "").strip().lower()


def is_helcim(name) -> bool:
	return _clean(name).startswith("helcim")


def is_cheque(name) -> bool:
	"""The stores don't take cheques, whatever the POS Profile lists."""
	return bool(CHEQUE_WORDS & set(re.findall(r"[a-z]+", _clean(name))))


def has_no_button(name, accepted=False) -> bool:
	"""A method the register can really take always keeps its button."""
	if is_cheque(name):
		return True
	if accepted:
		return False
	name = _clean(name)
	# Loyalty has its own button below the payment methods.
	return name in BOOKKEEPING or name.startswith("loyalty") or bool(ONLINE_WORDS & set(re.findall(r"[a-z]+", name)))


def arrange(modes: list[dict], chosen_card_mode=None) -> list[dict]:
	"""Set `hidden` and `label` on each method, and `card_off` on a Helcim button that can't charge.

	A register can list more than one Helcim method, but only the one chosen in Helcim Settings
	charges the card. So there is one Helcim button, for that one.
	"""
	for mode in modes:
		mode["label"] = "Helcim" if is_helcim(mode["mode_of_payment"]) else mode["mode_of_payment"]
		mode["card_off"] = False
		mode["hidden"] = bool(mode.get("hidden") or has_no_button(mode["mode_of_payment"], mode.get("accepted")))

	shown = [mode for mode in modes if not mode["hidden"]]
	helcim = [mode for mode in shown if is_helcim(mode["mode_of_payment"])]
	keep = next((mode for mode in shown if mode.get("is_card")), None)
	if not keep and helcim:
		keep = next((mode for mode in helcim if mode["mode_of_payment"] == chosen_card_mode), helcim[0])
		keep["card_off"] = True
	for mode in helcim:
		mode["hidden"] = mode is not keep
	if keep in helcim and keep is not helcim[0]:
		# The button stays where the register lists its first Helcim method.
		modes.remove(keep)
		modes.insert(modes.index(helcim[0]), keep)
	return modes
