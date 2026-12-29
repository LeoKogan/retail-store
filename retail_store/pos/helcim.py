"""Card / Helcim hook for the web register.

The business is moving card payments from Clover to Helcim. Card processing
lives in the separate LeoKogan/helcim_integration app. This module only
records the tender and, when that app is installed, calls its hook.

helcim_integration can implement either:

* a hook ``retail_store_card_payment`` in its hooks.py, or
* a whitelisted method ``helcim_integration.pos.charge``.

The hook / method receives a dict and should return
``{"ok": True, "reference": "..."}`` or throw. If neither is present the
cashier confirms the terminal approved the amount and the Mode of Payment
is recorded as-is.
"""

from __future__ import annotations

import frappe
from frappe import _


CARD_MODE_HINTS = ("helcim", "clover", "card", "credit card", "debit")


def is_card_mode(mode_of_payment: str | None, mode_type: str | None = None) -> bool:
	name = (mode_of_payment or "").lower()
	if any(hint in name for hint in CARD_MODE_HINTS):
		return True
	return (mode_type or "") == "Bank" and "ecom" not in name and "gift" not in name


def charge_card(payload: dict) -> dict:
	"""Ask helcim_integration to charge, or fall back to a manual card tender."""
	hooks = frappe.get_hooks("retail_store_card_payment") or []
	for path in hooks:
		result = frappe.get_attr(path)(payload) or {}
		if result.get("ok") is False:
			frappe.throw(result.get("message") or _("The card payment was declined."))
		return {"processed": True, "reference": result.get("reference"), "provider": path}

	if frappe.db.exists("Module Def", "Helcim Integration") or "helcim_integration" in frappe.get_installed_apps():
		method = "helcim_integration.pos.charge"
		try:
			result = frappe.get_attr(method)(payload) or {}
		except Exception:
			# The app is installed but this version has no POS charge helper yet.
			result = None
		if result is not None:
			if result.get("ok") is False:
				frappe.throw(result.get("message") or _("The card payment was declined."))
			return {"processed": True, "reference": result.get("reference"), "provider": method}

	return {
		"processed": False,
		"reference": payload.get("reference"),
		"provider": None,
		"message": _("Card processing is not connected. Confirm the terminal approved the amount."),
	}
