"""Paginated customer directory for /customers."""

from __future__ import annotations

import json
import math

import frappe

from retail_store.customer_directory import UNRESTRICTED, T, build_query, clean, format_phone
from retail_store.pos.access import require_till

RELATED = ("Contact", "Address", "Sales Invoice", "POS Invoice")


def permitted_sources() -> dict:
	"""Related records the current user may read, using Frappe's own list permissions."""
	from frappe.model.db_query import DatabaseQuery

	sources = {}
	for doctype in RELATED:
		try:
			query = str(
				DatabaseQuery(doctype).execute(
					fields=["name"], run=False, limit_page_length=0, order_by=T(doctype) + ".name asc"
				)
			)
		except frappe.PermissionError:
			frappe.clear_last_message()
			sources[doctype] = None
			continue

		# If Frappe added no permission conditions, read the table directly.
		# Restricted queries are used exactly as Frappe generated them.
		original = query
		suffix = " order by " + T(doctype) + ".name asc"
		trimmed = query.rstrip()
		if trimmed.endswith(suffix):
			query = trimmed[: -len(suffix)].rstrip()
		expected = "select `name`\nfrom " + T(doctype)
		if query == expected:
			sources[doctype] = UNRESTRICTED
		else:
			# The outer statement uses bound parameters, so literal percent signs
			# inside the framework-generated permission query must be doubled.
			sources[doctype] = original.replace("%", "%%")

	if sources.get("POS Invoice") and not frappe.db.sql("SELECT name FROM " + T("POS Invoice") + " LIMIT 1"):
		sources["POS Invoice"] = None
	return sources


@frappe.whitelist(methods=["POST"])
def get_customer_directory(filters: dict | str | None = None, include_options: int | str = 0) -> dict:
	"""The same staff audience as the existing customer list."""
	require_till()
	if isinstance(filters, str):
		filters = json.loads(filters) if filters else {}
	if filters is None:
		filters = {}
	if not isinstance(filters, dict):
		frappe.throw(frappe._("Invalid customer filters."))

	sources = permitted_sources()
	query = build_query(filters, sources)
	params = dict(query["params"])
	rows = frappe.db.sql(query["sql"], query["values"], as_dict=True)
	if rows:
		total = int(rows[0].total_count)
	elif params["page"] == 1:
		total = 0
	else:
		total = int(frappe.db.sql(query["count_sql"], query["values"])[0][0])

	pages = max(1, math.ceil(total / params["page_size"]))
	page = min(params["page"], pages)
	if page != params["page"] and total:
		values = dict(query["values"])
		values[query["offset_key"]] = (page - 1) * params["page_size"]
		rows = frappe.db.sql(query["sql"], values, as_dict=True)

	result_rows = []
	for row in rows:
		phone = format_phone(row.phone)
		result_rows.append(
			{
				"name": row.name,
				"customer_name": clean(row.customer_name) or row.name,
				"customer_group": clean(row.customer_group),
				"email_id": clean(row.email_id),
				"phone_display": phone["display"],
				"phone_href": phone["href"],
				"city": clean(row.city),
				"province": clean(row.province),
				"last_purchase": str(row.last_purchase)[:10] if row.last_purchase else "",
				"created": str(row.creation)[:10] if row.creation else "",
			}
		)

	params["page"] = page
	result = {
		"rows": result_rows,
		"total": total,
		"page": page,
		"pages": pages,
		"params": params,
		"show_purchases": bool(sources.get("Sales Invoice") or sources.get("POS Invoice")),
	}
	if str(include_options).lower() in ("1", "true"):
		base = build_query({}, sources)
		found = frappe.db.sql(
			f"{base['with']} SELECT DISTINCT d.customer_group, d.territory, d.province FROM directory d",
			base["values"],
			as_dict=True,
		)
		result["options"] = {
			key: sorted({clean(row.get(key)) for row in found if clean(row.get(key))}, key=str.casefold)
			for key in ("customer_group", "territory", "province")
		}
	return result
