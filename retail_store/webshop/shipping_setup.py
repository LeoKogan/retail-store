"""Idempotent setup for online shop shipping rates.

Called from retail_store.webshop.setup.setup_all, so it also runs on migrate and
from the cutover step that calls setup_all. It never overwrites rates or other
values staff have saved in Webshop Shipping Settings.
"""

from __future__ import annotations

import frappe
from frappe.utils import cint

from retail_store.webshop.shipping import ORIGIN_POSTAL_CODES

SETTINGS = "Webshop Shipping Settings"
INCOME_ACCOUNT_NAME = "Shipping Income"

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
		f"{INCOME_ACCOUNT_NAME} - {abbr}",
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
	existing = find_shipping_income_account(company)
	if existing:
		return existing
	abbr = frappe.db.get_value("Company", company, "abbr")
	parent = frappe.db.get_value("Account", {"company": company, "account_name": "Indirect Income", "is_group": 1}, "name")
	if not parent:
		parent = frappe.db.get_value("Account", {"company": company, "root_type": "Income", "is_group": 1, "parent_account": ["in", ["", None]]}, "name")
	if not parent:
		return None
	name = f"{INCOME_ACCOUNT_NAME} - {abbr}"
	if frappe.db.exists("Account", name):
		return None
	doc = frappe.get_doc(
		{
			"doctype": "Account",
			"account_name": INCOME_ACCOUNT_NAME,
			"company": company,
			"parent_account": parent,
			"root_type": "Income",
			"is_group": 0,
		}
	)
	doc.flags.ignore_permissions = True
	doc.insert(ignore_permissions=True)
	return doc.name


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
		s.origin_postal_code = ORIGIN_POSTAL_CODES.get(s.origin_store, "T3B 5X4")
		changed = True
	if not s.shipping_label:
		s.shipping_label = "Shipping"
		changed = True
	if not s.outside_area_action:
		s.outside_area_action = "Use fallback rate"
		changed = True
	if company and not s.shipping_income_account:
		account = ensure_shipping_income_account(company)
		if account:
			s.shipping_income_account = account
			changed = True
	if changed:
		s.flags.ignore_permissions = True
		s.save(ignore_permissions=True)
	return {"changed": changed, "seeded": seeded, "account": s.shipping_income_account}


def shipping_income_account(company: str) -> str | None:
	if frappe.db.exists("DocType", SETTINGS):
		account = frappe.db.get_single_value(SETTINGS, "shipping_income_account")
		if account and frappe.db.exists("Account", account):
			return account
	return find_shipping_income_account(company)
