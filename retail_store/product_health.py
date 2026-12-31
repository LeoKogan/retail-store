"""Product health checks that replace the old Product-Health-Monitor script.

Report only: nothing is changed. The checks are:
* negative stock (a Bin below zero, in any warehouse);
* disabled Items that still have stock;
* Items without a picture;
* Items with stock but no selling price;
* Items whose Brand differs from their Supplier (consigned products are checked in the consignor app);
* SKUs that are not in the store format XXX-YYY-0001 or XXX-SUPPLIERSKU, in capitals.
  This is a warning only, until the SKU rules are decided.

Consignor-specific checks (consignor rate, brand, disabled consignors) are in the
Retail Consignor Management app.

The daily email is off until it is turned on in Retail Store Settings.
"""

import re

import frappe
from frappe import _
from frappe.utils import cint, flt

SETTINGS = "Retail Store Settings"

# XXX-YYY-0001, or XXX- followed by the supplier's own SKU (letters, digits, dots, dashes).
SKU_NUMBERED = re.compile(r"^[A-Z0-9]{2,4}-[A-Z0-9]{2,6}-\d{4}$")
SKU_SUPPLIER = re.compile(r"^[A-Z0-9]{2,4}-[A-Z0-9][A-Z0-9.\-]*$")


def sku_problem(sku):
	"""Why a SKU is not in the store format, or None."""
	sku = (sku or "").strip()
	if not sku:
		return "SKU is empty"
	if sku != sku.upper():
		return "SKU is not in capital letters"
	if SKU_NUMBERED.match(sku) or SKU_SUPPLIER.match(sku):
		return None
	return "SKU is not XXX-YYY-0001 or XXX-SUPPLIERSKU"


ALL_CHECKS = {"negative", "disabled", "image", "price", "brand", "sku"}


def find_issues(checks=None):
	"""Rows {check, item, item_name, warehouse, detail}. checks limits which checks run.

	None means every check. An empty list or set means no checks run.
	"""
	if checks is None:
		checks = set(ALL_CHECKS)
	else:
		checks = set(checks)
	if not checks:
		return []
	issues = []
	items = {
		i.name: i
		for i in frappe.get_all(
			"Item",
			filters={"has_variants": 0},
			fields=["name", "item_name", "disabled", "image", "brand", "is_stock_item", "end_of_life"],
			limit_page_length=0,
		)
	}
	stock = defaultdict_qty()
	for bin_row in frappe.get_all(
		"Bin", fields=["item_code", "warehouse", "actual_qty"], limit_page_length=0
	):
		if bin_row.item_code not in items:
			continue
		qty = flt(bin_row.actual_qty)
		stock[bin_row.item_code] += qty
		if "negative" in checks and qty < 0:
			issues.append(row("Negative stock", bin_row.item_code, items, bin_row.warehouse, f"{qty:g} on hand"))

	priced = None
	if "price" in checks:
		price_list = frappe.db.get_single_value("Selling Settings", "selling_price_list")
		priced = set(
			frappe.get_all(
				"Item Price",
				filters={"selling": 1, "customer": ["is", "not set"], **({"price_list": price_list} if price_list else {})},
				pluck="item_code",
				limit_page_length=0,
			)
		)

	suppliers = {}
	if "brand" in checks:
		for link in frappe.get_all(
			"Item Supplier", filters={"parenttype": "Item"}, fields=["parent", "supplier"], limit_page_length=0
		):
			if link.supplier:
				suppliers.setdefault(link.parent, set()).add(link.supplier)
		# Consigned products have their own brand check in the consignor app.
		if frappe.db.exists("DocType", "Consignor Product"):
			for item_code in frappe.get_all(
				"Consignor Product", filters={"item": ["is", "set"]}, pluck="item", limit_page_length=0
			):
				suppliers.pop(item_code, None)

	for name, item in sorted(items.items()):
		qty = stock.get(name, 0)
		if "disabled" in checks and cint(item.disabled) and qty > 0:
			issues.append(row("Disabled with stock", name, items, "", f"{qty:g} on hand"))
		if cint(item.disabled):
			continue
		if "image" in checks and not item.image and qty > 0:
			issues.append(row("No picture", name, items, "", f"{qty:g} on hand"))
		if priced is not None and name not in priced and qty > 0:
			issues.append(row("No selling price", name, items, "", f"{qty:g} on hand"))
		if "brand" in checks and name in suppliers:
			names = suppliers[name]
			if not item.brand:
				issues.append(row("Brand differs from supplier", name, items, "", f"no brand; supplier {', '.join(sorted(names))}"))
			elif item.brand not in names:
				issues.append(
					row("Brand differs from supplier", name, items, "", f"brand {item.brand}; supplier {', '.join(sorted(names))}")
				)
		if "sku" in checks:
			problem = sku_problem(name)
			if problem:
				issues.append(row("SKU format (warning)", name, items, "", problem))
	return issues


def defaultdict_qty():
	from collections import defaultdict

	return defaultdict(float)


def row(check, item, items, warehouse, detail):
	return frappe._dict(
		check=check, item=item, item_name=items[item].item_name, warehouse=warehouse, detail=detail
	)


def enabled_checks(settings):
	checks = set()
	for field, check in (
		("health_check_negative_stock", "negative"),
		("health_check_disabled_stock", "disabled"),
		("health_check_missing_image", "image"),
		("health_check_missing_price", "price"),
		("health_check_brand_supplier", "brand"),
		("health_check_sku_format", "sku"),
	):
		# Unset (never stored) follows the DocType default of on. A stored 0 stays off.
		value = settings.get(field)
		if value in (None, "") or cint(value):
			checks.add(check)
	return checks


def summary(issues):
	counts = {}
	for issue in issues:
		counts[issue.check] = counts.get(issue.check, 0) + 1
	return counts


def render_html(issues, limit=200):
	from frappe.utils import escape_html

	if not issues:
		return "<p>No product health issues found.</p>"
	parts = ["<p>" + ", ".join(f"{escape_html(k)}: {v}" for k, v in summary(issues).items()) + "</p>"]
	parts.append("<table border='1' cellpadding='4' style='border-collapse:collapse'>")
	parts.append("<tr><th>Check</th><th>Item</th><th>Name</th><th>Warehouse</th><th>Detail</th></tr>")
	for issue in issues[:limit]:
		parts.append(
			"<tr>"
			+ "".join(
				f"<td>{escape_html(str(issue.get(f) or ''))}</td>"
				for f in ("check", "item", "item_name", "warehouse", "detail")
			)
			+ "</tr>"
		)
	parts.append("</table>")
	if len(issues) > limit:
		parts.append(f"<p>and {len(issues) - limit} more in the Product Health report.</p>")
	return "".join(parts)


def health_text(now, issues):
	from retail_store.staff_notifications import join_text
	from retail_store.site_branding import prefixed

	prefix = prefixed("")

	if not issues:
		return join_text([f"{prefix}{now:%b} {now.day}: no product health issues."])
	counts = summary(issues)
	details = "; ".join(f"{check} {count}" for check, count in counts.items())
	return join_text([f"{prefix}{now:%b} {now.day}: {len(issues)} product issues", details])


def run_hourly():
	"""Scheduled hourly; sends once a day at the hour set in Retail Store Settings."""
	from retail_store import staff_notifications as n
	from retail_store.sales_reports import setting, store_now

	settings = frappe.get_cached_doc(SETTINGS)
	if not cint(settings.get("product_health_email_enabled")):
		return False
	now = store_now()
	if now.hour != cint(setting(settings, "product_health_hour", 10)):
		return False
	try:
		subscribers = n.get_subscribers(n.PRODUCT_HEALTH, record_notes=True)
		if not n.has_subscribers(subscribers):
			return False
		issues = find_issues(enabled_checks(settings))
		if not issues and not cint(settings.get("product_health_send_when_clean")):
			return False
		return n.deliver(
			n.PRODUCT_HEALTH,
			subscribers,
			lambda: {
				"subject": f"{now:%Y/%m/%d} Product Health Report ({len(issues)} issues)",
				"message": render_html(issues),
			},
			lambda: health_text(now, issues),
		)
	except Exception:
		frappe.log_error(title="Product health report failed", message=frappe.get_traceback())
		return False
