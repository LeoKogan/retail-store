"""Server-side supplier list for the catalog back office.

Uses standard ERPNext Supplier and Contact records. Contact details are
returned only when the current user may read both the Supplier and the Contact.
"""

from __future__ import annotations

import re

import frappe
from frappe import _

from retail_store.pos.access import parse_json, require_catalog

# Consignors are kept as Suppliers (External POS lists them as suppliers), but the
# suppliers page is for wholesale suppliers, so this group is hidden unless asked for.
CONSIGNOR_GROUP = "Consignor"

SORT_COLUMNS = {
	"supplier_name": "supplier_name",
	"contact_name": "contact_name",
	"email": "email",
	"phone": "phone",
	"product_count": "product_count",
	"supplier_group": "supplier_group",
	"disabled": "disabled",
}


def _choice(value, allowed, label, default):
	value = default if value in (None, "") else value
	if not isinstance(value, str) or value not in allowed:
		frappe.throw(_("Invalid {0}.").format(label))
	return value


def _integer(value, default, label):
	if value in (None, ""):
		return default
	try:
		if isinstance(value, bool) or str(int(value)) != str(value).strip():
			raise ValueError
		return int(value)
	except (TypeError, ValueError, OverflowError):
		frappe.throw(_("Invalid {0}.").format(label))


def _permitted(doctype: str) -> str:
	"""Return Frappe's permission-filtered query, escaped for a parameterized query."""
	from frappe.database.query import Engine

	query = Engine().get_query(doctype, fields=["name"], ignore_permissions=False)
	return query.get_sql().replace("%", "%%")


def _restricted(doctype: str) -> str:
	"""Catalog-only listing, still honoring company restrictions."""
	from erpnext.stock.doctype.company_restriction.company_restriction import get_permission_query_conditions

	condition = get_permission_query_conditions(frappe.session.user, doctype)
	table = frappe.qb.DocType(doctype)
	query = frappe.qb.from_(table).select(table.name)
	if condition:
		if isinstance(condition, str):
			return f"SELECT name FROM `tab{doctype}` WHERE ({condition})".replace("%", "%%")
		query = query.where(condition)
	return query.get_sql().replace("%", "%%")


def _like(value: str) -> str:
	# Treat user input as literal text, including SQL wildcard characters.
	return "%" + value.replace("!", "!!").replace("%", "!%").replace("_", "!_") + "%"


def _build_query() -> tuple[str, dict]:
	from frappe.model import get_permitted_fields

	can_read_suppliers = bool(frappe.has_permission("Supplier", "read"))
	# The catalog previously listed basic supplier information for all catalog
	# staff, including store roles without Desk access to Supplier. Preserve
	# that basic list without exposing contact details to those users.
	suppliers = _permitted("Supplier") if can_read_suppliers else _restricted("Supplier")

	can_read_contacts = can_read_suppliers and bool(frappe.has_permission("Contact", "read"))
	supplier_fields = set(get_permitted_fields("Supplier", permission_type="read")) if can_read_suppliers else set()
	contact_fields = set(get_permitted_fields("Contact", permission_type="read")) if can_read_contacts else set()

	def field(alias, name, allowed):
		return f"{alias}.`{name}`" if name in allowed else "NULL"

	contacts = _permitted("Contact") if can_read_contacts else "SELECT name FROM `tabContact` WHERE 1=0"
	primary = field("s", "supplier_primary_contact", supplier_fields)
	s_email = field("s", "email_id", supplier_fields if can_read_contacts else set())
	s_phone = field("s", "mobile_no", supplier_fields if can_read_contacts else set())

	def c(name):
		return field("ct", name, contact_fields)

	can_items = bool(frappe.has_permission("Item", "read"))
	items = _permitted("Item") if can_items else (
		_restricted("Item") if not can_read_suppliers else "SELECT name FROM `tabItem` WHERE 1=0"
	)

	email_children = (
		"SELECT ce.parent, ce.email_id FROM `tabContact Email` ce WHERE ce.parenttype='Contact'"
		if can_read_contacts and "email_id" in contact_fields
		else "SELECT NULL AS parent, NULL AS email_id FROM `tabContact Email` WHERE 1=0"
	)
	phone_children = (
		"SELECT cp.parent, cp.phone FROM `tabContact Phone` cp WHERE cp.parenttype='Contact'"
		if can_read_contacts and {"phone", "mobile_no"}.issubset(contact_fields)
		else "SELECT NULL AS parent, NULL AS phone FROM `tabContact Phone` WHERE 1=0"
	)

	description = "s.supplier_details"
	if can_read_suppliers and "supplier_details" not in supplier_fields:
		description = "NULL"

	cte = f"""
	WITH
	visible_suppliers AS ({suppliers}),
	visible_contacts AS ({contacts}),
	visible_items AS ({items}),
	contact_links AS (
		SELECT s.name AS supplier, {primary} AS contact, 0 AS priority
		FROM `tabSupplier` s
		JOIN visible_suppliers vs ON vs.name=s.name
		WHERE COALESCE({primary}, '') <> ''
		UNION ALL
		SELECT dl.link_name AS supplier, dl.parent AS contact,
			CASE WHEN ct.is_primary_contact=1 THEN 1 ELSE 2 END AS priority
		FROM `tabDynamic Link` dl
		JOIN `tabContact` ct ON ct.name=dl.parent
		JOIN visible_suppliers vs ON vs.name=dl.link_name
		WHERE dl.parenttype='Contact' AND dl.parentfield='links' AND dl.link_doctype='Supplier'
	),
	contacts_ranked AS (
		SELECT cl.supplier, ct.name AS contact,
			TRIM(CONCAT_WS(' ', NULLIF(TRIM({c('first_name')}), ''),
				NULLIF(TRIM({c('middle_name')}), ''), NULLIF(TRIM({c('last_name')}), ''))) AS contact_name,
			{c('email_id')} AS email,
			{c('phone')} AS phone,
			{c('mobile_no')} AS mobile,
			ROW_NUMBER() OVER (
				PARTITION BY cl.supplier
				ORDER BY MIN(cl.priority), ct.creation, ct.name
			) AS rn
		FROM contact_links cl
		JOIN `tabContact` ct ON ct.name=cl.contact
		JOIN visible_contacts vc ON vc.name=ct.name
		GROUP BY cl.supplier, ct.name
	),
	contact_emails AS ({email_children}),
	contact_phones AS ({phone_children}),
	emails AS (
		SELECT s.name AS supplier, {s_email} AS email
		FROM `tabSupplier` s JOIN visible_suppliers vs ON vs.name=s.name
		UNION
		SELECT cr.supplier, cr.email FROM contacts_ranked cr
		UNION
		SELECT cr.supplier, ce.email_id FROM contacts_ranked cr
		JOIN contact_emails ce ON ce.parent=cr.contact
	),
	phones AS (
		SELECT s.name AS supplier, {s_phone} AS phone
		FROM `tabSupplier` s JOIN visible_suppliers vs ON vs.name=s.name
		UNION
		SELECT cr.supplier, cr.phone FROM contacts_ranked cr
		UNION
		SELECT cr.supplier, cr.mobile FROM contacts_ranked cr
		UNION
		SELECT cr.supplier, cp.phone FROM contacts_ranked cr
		JOIN contact_phones cp ON cp.parent=cr.contact
	),
	item_links AS (
		-- Migrated products use Item Default; other products may use Item Supplier.
		SELECT isp.supplier, isp.parent AS item
		FROM `tabItem Supplier` isp
		JOIN visible_items vi ON vi.name=isp.parent
		WHERE isp.parenttype='Item'
		UNION
		SELECT idef.default_supplier AS supplier, idef.parent AS item
		FROM `tabItem Default` idef
		JOIN visible_items vi ON vi.name=idef.parent
		WHERE idef.parenttype='Item' AND COALESCE(idef.default_supplier, '') <> ''
	),
	item_counts AS (
		SELECT supplier, COUNT(*) AS product_count FROM item_links GROUP BY supplier
	),
	email_counts AS (
		SELECT supplier, MIN(email) AS first_email FROM emails
		WHERE COALESCE(TRIM(email), '') <> '' GROUP BY supplier
	),
	phone_counts AS (
		SELECT supplier, MIN(phone) AS first_phone FROM phones
		WHERE COALESCE(TRIM(phone), '') <> '' GROUP BY supplier
	),
	supplier_data AS (
		SELECT s.name,
			COALESCE(NULLIF(s.supplier_name, ''), s.name) AS supplier_name,
			s.supplier_group, s.supplier_type, COALESCE(s.disabled, 0) AS disabled,
			{description} AS description,
			cr.contact,
			COALESCE(cr.contact_name, '') AS contact_name,
			COALESCE(NULLIF(cr.email, ''), NULLIF({s_email}, ''), ec.first_email, '') AS email,
			COALESCE(NULLIF(cr.phone, ''), NULLIF(cr.mobile, ''), NULLIF({s_phone}, ''), pc.first_phone, '') AS phone,
			COALESCE(ic.product_count, 0) AS product_count,
			CASE WHEN ec.supplier IS NULL THEN 0 ELSE 1 END AS has_email,
			CASE WHEN pc.supplier IS NULL THEN 0 ELSE 1 END AS has_phone
		FROM `tabSupplier` s
		JOIN visible_suppliers vs ON vs.name=s.name
		LEFT JOIN contacts_ranked cr ON cr.supplier=s.name AND cr.rn=1
		LEFT JOIN item_counts ic ON ic.supplier=s.name
		LEFT JOIN email_counts ec ON ec.supplier=s.name
		LEFT JOIN phone_counts pc ON pc.supplier=s.name
	)
	"""
	return cte, {"contacts_visible": can_read_contacts}


@frappe.whitelist()
def search_suppliers(
	filters=None, start: int = 0, limit: int = 50, sort_by: str = "supplier_name", sort_order: str = "asc"
) -> dict:
	"""Filter, sort and page suppliers in SQL before returning one page."""
	require_catalog()
	filters = parse_json(filters, {}) or {}
	if not isinstance(filters, dict):
		frappe.throw(_("Invalid supplier filters."))
	allowed = {
		"search", "has_email", "has_phone", "has_contact", "status", "supplier_group", "supplier_type",
		"has_products", "show_consignors",
	}
	if set(filters) - allowed:
		frappe.throw(_("Invalid supplier filters."))

	sort_by = _choice(sort_by, SORT_COLUMNS, _("sort column"), "supplier_name")
	sort_order = _choice(sort_order, {"asc", "desc"}, _("sort direction"), "asc")
	start = max(0, _integer(start, 0, _("page offset")))
	limit = _integer(limit, 50, _("page size"))
	if limit < 1:
		frappe.throw(_("Invalid page size."))
	limit = min(limit, 100)

	cte, access = _build_query()
	conditions = ["1=1"]
	params: dict = {}

	search = filters.get("search") or ""
	if not isinstance(search, str):
		frappe.throw(_("Invalid search text."))
	search = search.strip()[:200]
	if search:
		params["search"] = _like(search)
		match = [
			"d.name LIKE %(search)s ESCAPE '!'",
			"d.supplier_name LIKE %(search)s ESCAPE '!'",
			"EXISTS (SELECT 1 FROM contacts_ranked x WHERE x.supplier=d.name AND x.contact_name LIKE %(search)s ESCAPE '!')",
			"EXISTS (SELECT 1 FROM emails x WHERE x.supplier=d.name AND x.email LIKE %(search)s ESCAPE '!')",
			"EXISTS (SELECT 1 FROM phones x WHERE x.supplier=d.name AND x.phone LIKE %(search)s ESCAPE '!')",
		]
		# Find phone numbers even when the search omits their formatting.
		digits = re.sub(r"\D", "", search)
		if len(digits) >= 3 and re.fullmatch(r"[0-9\s()+.\-]+", search):
			params["digits"] = _like(digits)
			match.append(
				"EXISTS (SELECT 1 FROM phones x WHERE x.supplier=d.name "
				"AND REGEXP_REPLACE(x.phone, '[^0-9]', '') LIKE %(digits)s ESCAPE '!')"
			)
		conditions.append("(" + " OR ".join(match) + ")")

	for key in ("has_email", "has_phone", "has_contact", "has_products"):
		value = _choice(filters.get(key), {"", "yes", "no"}, key, "")
		if not value:
			continue
		if key in ("has_email", "has_phone"):
			expression = f"d.{key}=1"
		elif key == "has_contact":
			expression = "EXISTS (SELECT 1 FROM contacts_ranked x WHERE x.supplier=d.name AND x.contact_name <> '')"
		else:
			expression = "d.product_count > 0"
		conditions.append(f"({expression})" if value == "yes" else f"NOT ({expression})")

	status = _choice(filters.get("status"), {"", "enabled", "disabled"}, _("status"), "")
	if status:
		conditions.append("d.disabled=" + ("0" if status == "enabled" else "1"))

	for key in ("supplier_group", "supplier_type"):
		value = filters.get(key) or ""
		if not isinstance(value, str):
			frappe.throw(_("Invalid supplier filters."))
		if value:
			conditions.append(f"d.`{key}`=%({key})s")
			params[key] = value

	# Hide the Consignor group by default. "Show consignors" or choosing the
	# Consignor group in the group filter includes it. Applied in SQL, so totals,
	# sorting and paging stay server-side.
	show_consignors = _choice(filters.get("show_consignors"), {"", "yes", "no"}, _("show consignors"), "")
	group_filter = filters.get("supplier_group") or ""
	if show_consignors != "yes" and group_filter != CONSIGNOR_GROUP:
		conditions.append("COALESCE(d.supplier_group, '') <> %(consignor_group)s")
		params["consignor_group"] = CONSIGNOR_GROUP

	where = " AND ".join(conditions)
	total = int(frappe.db.sql(cte + f"SELECT COUNT(*) FROM supplier_data d WHERE {where}", params)[0][0])
	if start >= total:
		start = max(0, ((total - 1) // limit) * limit)

	column = SORT_COLUMNS[sort_by]
	empty_last = ""
	if sort_by not in ("product_count", "disabled"):
		empty_last = f"CASE WHEN COALESCE(d.`{column}`, '')='' THEN 1 ELSE 0 END ASC, "
	order = f"{empty_last}d.`{column}` {sort_order.upper()}, d.name ASC"
	rows = frappe.db.sql(
		cte + f"SELECT d.* FROM supplier_data d WHERE {where} ORDER BY {order} LIMIT %(limit)s OFFSET %(start)s",
		{**params, "limit": limit, "start": start},
		as_dict=True,
	)

	# Additional contact details are fetched only for the current page.
	for row in rows:
		row["emails"] = [row.email] if row.email else []
		row["phones"] = [row.phone] if row.phone else []
	if rows and access["contacts_visible"]:
		by_name = {row.name: row for row in rows}
		detail_params = {f"s{i}": row.name for i, row in enumerate(rows)}
		placeholders = ", ".join(f"%({key})s" for key in detail_params)
		details = frappe.db.sql(
			cte
			+ f"""SELECT supplier, 'email' AS kind, email AS value FROM emails WHERE supplier IN ({placeholders})
			UNION ALL
			SELECT supplier, 'phone' AS kind, phone AS value FROM phones WHERE supplier IN ({placeholders})""",
			detail_params,
			as_dict=True,
		)
		for detail in details:
			value = (detail.value or "").strip()
			if not value:
				continue
			target = by_name[detail.supplier]["emails" if detail.kind == "email" else "phones"]
			if value not in target:
				target.append(value)

	options = frappe.db.sql(
		cte + """SELECT DISTINCT supplier_group AS value, 'group' AS kind FROM supplier_data
		WHERE COALESCE(supplier_group, '') <> ''
		UNION
		SELECT DISTINCT supplier_type AS value, 'type' AS kind FROM supplier_data
		WHERE COALESCE(supplier_type, '') <> ''""",
		{},
		as_dict=True,
	)
	return {
		"rows": rows,
		"total": total,
		"start": start,
		"limit": limit,
		"contacts_visible": access["contacts_visible"],
		"options": {
			"supplier_groups": sorted(o.value for o in options if o.kind == "group"),
			"supplier_types": sorted(o.value for o in options if o.kind == "type"),
		},
	}
