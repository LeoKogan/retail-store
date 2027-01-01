"""Checkout tax from ERPNext Tax Rules for the destination country."""

from __future__ import annotations

import frappe
from frappe.utils import cint, flt, nowdate

EXPORT_TITLE = "Canada GST 0% - US exports"


def country_tax(country: str | None, customer_group: str | None = None, province: str | None = None) -> tuple[float, str | None, str | None]:
	"""Tax rate, template and account for a delivery to this country.

	Uses enabled ERPNext sales Tax Rules whose shipping country is the destination.
	Falls back to the company's default sales taxes template, as before.
	"""
	from retail_store.webshop import cart as cart_api

	if not country or not frappe.db.exists("DocType", "Tax Rule"):
		return cart_api.gst_rate()
	company = cart_api.company()
	today = nowdate()
	rules = frappe.get_all(
		"Tax Rule",
		filters={"tax_type": "Sales", "shipping_country": country, "use_for_shopping_cart": 1},
		fields=["*"],
		order_by="priority desc, creation asc",
	)
	from retail_store.webshop import cart as cart_module
	from retail_store.webshop.shipping import normalize_province

	group = customer_group or cart_module.webshop_settings().default_customer_group or "Individual"
	restricted = (
		"customer", "supplier", "item", "billing_city", "billing_county", "billing_state", "billing_zipcode",
		"billing_country", "tax_category", "supplier_group", "item_group",
		"shipping_city", "shipping_county", "shipping_zipcode",
	)
	# A rule for the shopper's shipping province wins over a country-wide rule.
	rules = sorted(rules, key=lambda r: 0 if r.get("shipping_state") else 1)

	def same_state(value):
		if not province or not value:
			return False
		if country == "Canada":
			return bool(normalize_province(province)) and normalize_province(value) == normalize_province(province)
		return value.strip().lower() == province.strip().lower()

	for rule in rules:
		if rule.company and rule.company != company:
			continue
		if rule.from_date and str(rule.from_date) > today:
			continue
		if rule.to_date and str(rule.to_date) < today:
			continue
		if rule.get("shipping_state") and not same_state(rule.get("shipping_state")):
			continue
		if any(rule.get(k) for k in restricted):
			continue
		if rule.customer_group and rule.customer_group != group:
			continue
		template = rule.sales_tax_template
		if not template:
			continue
		info = frappe.db.get_value("Sales Taxes and Charges Template", template, ["company", "disabled"], as_dict=True)
		if not info or info.company != company or cint(info.disabled):
			continue
		rows = frappe.get_all(
			"Sales Taxes and Charges",
			filters={"parent": template, "parenttype": "Sales Taxes and Charges Template"},
			fields=["rate", "account_head", "charge_type"],
			order_by="idx",
		)
		rate = sum(flt(r.rate) for r in rows if r.charge_type in ("On Net Total", "On Previous Row Total", "On Previous Row Amount"))
		account = rows[0].account_head if rows else None
		return rate, template, account
	return cart_api.gst_rate()


def setup_country_taxes(company: str | None) -> dict:
	"""Create the zero-rated US export template and its Tax Rule once per company."""
	if not company or not frappe.db.exists("DocType", "Tax Rule"):
		return {"skipped": "no company or Tax Rule"}
	flag = "webshop_us_export_tax_seeded:" + company
	if cint(frappe.db.get_default(flag)):
		return {"changed": False}
	if not frappe.db.exists("Country", "United States"):
		return {"skipped": "United States missing"}

	existing = frappe.db.exists(
		"Tax Rule", {"tax_type": "Sales", "company": company, "shipping_country": "United States"}
	)
	if existing:
		# Staff already configured US tax; keep their rule.
		frappe.db.set_default(flag, "1")
		return {"changed": False, "rule": existing}

	default = frappe.db.get_value(
		"Sales Taxes and Charges Template", {"company": company, "is_default": 1, "disabled": 0}, "name"
	)
	if not default:
		return {"skipped": "no default sales tax template"}
	account = frappe.db.get_value(
		"Sales Taxes and Charges",
		{"parent": default, "parenttype": "Sales Taxes and Charges Template"},
		"account_head",
		order_by="idx",
	)
	if not account:
		return {"skipped": "default sales tax template has no account"}

	abbr = frappe.db.get_value("Company", company, "abbr")
	template = f"{EXPORT_TITLE} - {abbr}"
	if not frappe.db.exists("Sales Taxes and Charges Template", template):
		doc = frappe.get_doc(
			{
				"doctype": "Sales Taxes and Charges Template",
				"title": EXPORT_TITLE,
				"company": company,
				"is_default": 0,
				"taxes": [
					{
						"charge_type": "On Net Total",
						"account_head": account,
						"rate": 0,
						"description": "GST @ 0 (export)",
					}
				],
			}
		)
		doc.insert(ignore_permissions=True)
		template = doc.name

	rule = frappe.get_doc(
		{
			"doctype": "Tax Rule",
			"tax_type": "Sales",
			"company": company,
			"use_for_shopping_cart": 1,
			"shipping_country": "United States",
			"sales_tax_template": template,
			"priority": 1,
		}
	)
	rule.insert(ignore_permissions=True)
	# Frappe fills some Link fields from global defaults. The rule applies to
	# every customer whose order is shipped to the United States.
	if rule.customer_group:
		rule.db_set("customer_group", None, update_modified=False)
	frappe.db.set_default(flag, "1")
	return {"changed": True, "template": template, "rule": rule.name}


def setup_customer_country() -> None:
	"""ERPNext Customer has no country; add one and make sure both territories exist."""
	if not frappe.db.exists("Custom Field", {"dt": "Customer", "fieldname": "custom_country"}):
		from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

		create_custom_fields(
			{
				"Customer": [
					{
						"fieldname": "custom_country",
						"label": "Country",
						"fieldtype": "Link",
						"options": "Country",
						"insert_after": "territory",
					}
				]
			},
			ignore_validate=True,
		)
	root = frappe.db.get_value("Territory", {"is_group": 1, "parent_territory": ["in", ["", None]]}, "name") or frappe.db.get_value(
		"Territory", {"is_group": 1, "parent_territory": ""}, "name"
	)
	if not root:
		return
	for country in ("Canada", "United States"):
		if not frappe.db.exists("Territory", country) and not cint(frappe.db.get_default("webshop_territory_seeded:" + country)):
			frappe.get_doc(
				{"doctype": "Territory", "territory_name": country, "parent_territory": root, "is_group": 0}
			).insert(ignore_permissions=True)
			frappe.db.set_default("webshop_territory_seeded:" + country, "1")
