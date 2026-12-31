"""Canadian webshop taxes based on the shipping province. Pickup is taxed in Alberta."""

from __future__ import annotations

import re

import frappe
from frappe import _
from frappe.utils import cint, flt

PROVINCE_NAMES = {
	"AB": "Alberta",
	"BC": "British Columbia",
	"MB": "Manitoba",
	"NB": "New Brunswick",
	"NL": "Newfoundland and Labrador",
	"NS": "Nova Scotia",
	"NT": "Northwest Territories",
	"NU": "Nunavut",
	"ON": "Ontario",
	"PE": "Prince Edward Island",
	"QC": "Quebec",
	"SK": "Saskatchewan",
	"YT": "Yukon",
}
HST_PROVINCES = {13: ("ON",), 14: ("NS",), 15: ("NB", "NL", "PE")}
PROVINCE_PRIORITY = 10
CANADA_PRIORITY = 5

RESTRICTED = (
	"customer", "supplier", "item", "billing_city", "billing_county", "billing_state", "billing_zipcode",
	"billing_country", "tax_category", "supplier_group", "item_group",
	"shipping_city", "shipping_county", "shipping_zipcode",
)


def province_mismatch(province: str | None, postal_code: str | None) -> str | None:
	"""Message when the chosen province does not match the postal code's first letter."""
	from retail_store.webshop.shipping import FSA_PROVINCE, normalize_province

	postal = re.sub(r"\s+", "", postal_code or "").upper()
	if not province or not postal:
		return None
	chosen = normalize_province(province)
	letter = postal[0]
	if letter not in FSA_PROVINCE:
		return None
	# Northwest Territories and Nunavut share X; both charge GST 5%.
	allowed = ("NT", "NU") if letter == "X" else (FSA_PROVINCE[letter],)
	if chosen in allowed:
		return None
	expected = " or ".join(PROVINCE_NAMES[p] for p in allowed)
	chosen_name = PROVINCE_NAMES.get(chosen, province)
	return _(
		"The postal code {0} starts with {1}, which is in {2}, but you chose {3}. "
		"Correct the province or the postal code."
	).format(postal_code.strip().upper(), letter, expected, chosen_name)


def find_tax_account(company: str, tax: str) -> str | None:
	"""Existing GST or HST payable liability account. Never creates an account."""
	rows = frappe.get_all(
		"Account",
		filters={"company": company, "is_group": 0, "root_type": "Liability", "disabled": 0},
		fields=["name", "account_name"],
		order_by="creation asc",
		limit_page_length=0,
	)

	def key(value):
		return re.sub(r"[^a-z]", "", (value or "").lower())

	combined = []
	for prefix in ("GST/HST", "HST/GST", "GST and HST"):
		combined += [prefix + " Payable", prefix + " Collected", prefix]
	gst = ["GST Payable", "GST Collected", "GST"]
	hst = ["HST Payable", "HST Collected", "HST"]
	# The cutover chart names its GST/HST payable account "GST". A chart with a
	# separate HST account records HST there.
	candidates = combined + (hst + gst if tax == "HST" else gst + hst)
	by_name = {}
	for row in rows:
		by_name.setdefault(key(row.account_name), row.name)
	for candidate in candidates:
		if key(candidate) in by_name:
			return by_name[key(candidate)]
	return None


def _template(company: str, title: str, rate: int, account: str | None, description: str) -> str | None:
	existing = frappe.db.get_value(
		"Sales Taxes and Charges Template", {"company": company, "title": title}, "name"
	)
	abbr = frappe.db.get_value("Company", company, "abbr")
	if not existing:
		existing = frappe.db.get_value(
			"Sales Taxes and Charges Template", {"company": company, "name": f"{title} - {abbr}"}, "name"
		)
	if existing:
		return existing
	if not account:
		return None
	doc = frappe.get_doc(
		{
			"doctype": "Sales Taxes and Charges Template",
			"title": title,
			"company": company,
			"is_default": 0,
			"taxes": [
				{
					"charge_type": "On Net Total",
					"account_head": account,
					"rate": rate,
					"description": description,
				}
			],
		}
	)
	doc.insert(ignore_permissions=True)
	return doc.name


def _general(rule) -> bool:
	return not rule.get("customer_group") and not any(rule.get(k) for k in RESTRICTED)


def setup_province_taxes(company: str | None) -> dict:
	"""Create missing HST templates and provincial Tax Rules. Never creates accounts."""
	from retail_store.webshop.shipping import normalize_province

	if not company or not frappe.db.exists("DocType", "Tax Rule"):
		return {"skipped": "no company or Tax Rule"}
	if not frappe.db.exists("Country", "Canada"):
		return {"skipped": "Canada missing"}

	hst_account = find_tax_account(company, "HST")
	gst = (
		frappe.db.get_value("Sales Taxes and Charges Template", {"company": company, "title": "Canada GST 5%"}, "name")
		or frappe.db.get_value(
			"Sales Taxes and Charges Template", {"company": company, "is_default": 1, "disabled": 0}, "name"
		)
	)
	if gst:
		info = frappe.db.get_value(
			"Sales Taxes and Charges Template", gst, ["company", "disabled"], as_dict=True
		)
		rows = frappe.get_all(
			"Sales Taxes and Charges",
			filters={"parent": gst, "parenttype": "Sales Taxes and Charges Template"},
			fields=["rate", "charge_type", "account_head"],
		)
		if (
			not info
			or info.company != company
			or cint(info.disabled)
			or len(rows) != 1
			or rows[0].charge_type != "On Net Total"
			or flt(rows[0].rate) != 5
		):
			gst = None

	gst_account = find_tax_account(company, "GST")
	if not gst and gst_account:
		# A disabled or differently configured template with the same name is kept.
		# Use a distinct title only when that name is already taken.
		taken = frappe.db.exists("Sales Taxes and Charges Template", {"company": company, "title": "Canada GST 5%"})
		gst = _template(
			company,
			"Canada GST 5% - Webshop" if taken else "Canada GST 5%",
			5,
			gst_account,
			"GST @ 5.0",
		)

	templates = {5: gst}
	for rate in HST_PROVINCES:
		templates[rate] = _template(company, f"Canada HST {rate}%", rate, hst_account, f"HST @ {rate}.0")

	rules = frappe.get_all(
		"Tax Rule",
		filters={"tax_type": "Sales", "company": company},
		fields=["*"],
		order_by="creation asc",
		limit_page_length=0,
	)
	canadian = frappe.get_all(
		"Tax Rule",
		filters={"tax_type": "Sales"},
		fields=["*"],
		limit_page_length=0,
	)
	# Province rules must outrank generic Canada rules, including company-independent ones.
	generic_priorities = [
		cint(r.priority)
		for r in canadian
		if (not r.company or r.company == company)
		and not r.shipping_state
		and r.shipping_country in (None, "", "Canada")
	]
	province_priority = max([PROVINCE_PRIORITY] + [p + 1 for p in generic_priorities])

	created = []
	missing = []

	def ensure(state: str | None, template: str | None, priority: int) -> None:
		label = state or "Canada"
		for rule in rules:
			if not cint(rule.use_for_shopping_cart) or rule.shipping_country != "Canada" or not _general(rule):
				continue
			if state:
				if normalize_province(rule.shipping_state) == normalize_province(state):
					return
			elif not rule.shipping_state:
				return
		if not template:
			missing.append(label)
			return
		rule = frappe.get_doc(
			{
				"doctype": "Tax Rule",
				"tax_type": "Sales",
				"company": company,
				"use_for_shopping_cart": 1,
				"shipping_country": "Canada",
				"shipping_state": state,
				"sales_tax_template": template,
				"priority": priority,
			}
		)
		rule.insert(ignore_permissions=True)
		if rule.customer_group:
			rule.db_set("customer_group", None, update_modified=False)
		created.append(rule.name)
		rules.append(frappe._dict(rule.as_dict()))

	for code, name in PROVINCE_NAMES.items():
		rate = next((r for r, provinces in HST_PROVINCES.items() if code in provinces), 5)
		ensure(name, templates.get(rate), province_priority)
	ensure(None, templates.get(5), CANADA_PRIORITY)

	used = {}
	for rate, template in templates.items():
		if template:
			used[template] = frappe.get_all(
				"Sales Taxes and Charges",
				filters={"parent": template, "parenttype": "Sales Taxes and Charges Template"},
				pluck="account_head",
				order_by="idx",
			)
	return {
		"changed": bool(created),
		"account": hst_account or gst_account,
		"templates": {str(k): v for k, v in templates.items()},
		"template_accounts": used,
		"created_rules": created,
		"missing": missing,
	}
