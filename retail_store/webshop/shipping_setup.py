"""Idempotent setup for online shop shipping rates.

Called from retail_store.webshop.setup.setup_all, so it also runs on migrate and
from the cutover step that calls setup_all. It never overwrites rates or other
values staff have saved in Webshop Shipping Settings.
"""

from __future__ import annotations

import re

import frappe
from frappe.utils import cint

from retail_store.webshop.shipping import ORIGIN_POSTAL_CODES, fsa_of

SETTINGS = "Webshop Shipping Settings"

# Example rates only, so shipping can be tested. Not carrier prices.
EXAMPLE_RATES = [
	{"distance_from_km": 0, "distance_to_km": 30, "order_from": 0, "order_to": 0, "rate": 8, "free_over": 75, "note": "Example: Calgary area"},
	{"distance_from_km": 30.01, "distance_to_km": 400, "order_from": 0, "order_to": 0, "rate": 12, "free_over": 100, "note": "Example: regional, e.g. Edmonton"},
	{"distance_from_km": 400.01, "distance_to_km": 1500, "order_from": 0, "order_to": 0, "rate": 16, "free_over": 150, "note": "Example: e.g. Vancouver"},
	{"distance_from_km": 1500.01, "distance_to_km": 0, "order_from": 0, "order_to": 0, "rate": 22, "free_over": 200, "note": "Example: rest of Canada, e.g. Toronto"},
]
EXAMPLE_FALLBACK_RATE = 25


def find_shipping_income_account(company: str) -> str | None:
	"""Existing income account for shipping charges, or None. Never creates one."""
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


def store_postal_code(store: str | None) -> str:
	"""Postal code from the origin store's Address record, or the known store postal code."""
	store = store or "CFM West"
	if frappe.db.exists("DocType", "Store Outlets"):
		meta = frappe.get_meta("Store Outlets")
		outlets = frappe.get_all("Store Outlets", fields=["*"], order_by="name")
		matches = [o for o in outlets if (o.get("name") or "").lower() == store.lower()]
		matches += [o for o in outlets if o not in matches and (o.get("warehouse") or "").lower().startswith(store.lower())]
		for outlet in matches:
			for field in ("address", "outlet_address"):
				address = outlet.get(field) if meta.has_field(field) else None
				if not address or not frappe.db.exists("Address", address):
					continue
				code = re.sub(r"\s+", "", frappe.db.get_value("Address", address, "pincode") or "").upper()
				if len(code) == 6 and fsa_of(code):
					return f"{code[:3]} {code[3:]}"
	return ORIGIN_POSTAL_CODES.get(store, "T3B 5X4")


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
		if not valid:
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
	return {"changed": changed, "seeded": seeded, "account": s.shipping_income_account}


def shipping_income_account(company: str) -> str | None:
	if frappe.db.exists("DocType", SETTINGS):
		account = frappe.db.get_single_value(SETTINGS, "shipping_income_account")
		if account and frappe.db.exists("Account", {"name": account, "company": company, "is_group": 0}):
			return account
	return ensure_shipping_income_account(company)
