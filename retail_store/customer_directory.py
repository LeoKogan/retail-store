"""Display formatting and server-side queries for the staff customer list.

This module only builds SELECT statements. Stored customer data is never changed.
"""

from __future__ import annotations

import math
import re
from datetime import date, timedelta

PAGE_SIZES = (25, 50, 100)
EMPTY = {"", "none", "null", "nan", "undefined"}

PROVINCES = {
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

_EXTENSION = re.compile(
	r"^(?P<main>.*?\d.*?)[\s,;]*(?:extension|extn|ext\.?|x\.?|#)\s*[.:#]?\s*(?P<ext>\d{1,10})\s*$",
	re.IGNORECASE,
)
_RFC_EXTENSION = re.compile(r"^(?P<main>.*?);\s*ext\s*=\s*(?P<ext>\d{1,10})\s*$", re.IGNORECASE)


def clean(value) -> str:
	if value is None:
		return ""
	if isinstance(value, float):
		if not math.isfinite(value):
			return ""
		if value.is_integer():
			return str(int(value))
	text = str(value).strip()
	return "" if text.lower() in EMPTY else text


def digits(value) -> str:
	return re.sub(r"[^0-9]", "", str(value or ""))


def format_phone(value) -> dict:
	"""Return display text and an E.164 click-to-call URI."""
	text = clean(value)
	if not text:
		return {"display": "", "href": ""}

	# Values that passed through a spreadsheet or a float column.
	if re.fullmatch(r"\+?[0-9]{7,15}\.0+", text):
		text = text.split(".", 1)[0]

	main, extension = text, ""
	match = _RFC_EXTENSION.match(text) or _EXTENSION.match(text)
	if match:
		main, extension = match.group("main").strip(), match.group("ext")

	suffix = f" ext. {extension}" if extension else ""
	if not re.fullmatch(r"[+0-9().\s\-]+", main) or main.count("+") > 1:
		return {"display": text, "href": ""}

	number = digits(main)
	international = main.startswith("+") or main.startswith("(+")
	if "+" in main and not international:
		return {"display": text, "href": ""}

	def linked(display: str, e164: str) -> dict:
		return {
			"display": display + suffix,
			"href": "tel:" + e164 + (f";ext={extension}" if extension else ""),
		}

	national = ""
	if international:
		if number.startswith("1") and len(number) == 11:
			national = number[1:]
		elif not number.startswith("1") and 7 <= len(number) <= 15 and not number.startswith("0"):
			return linked(main, "+" + number)
	elif len(number) == 10:
		national = number
	elif len(number) == 11 and number.startswith("1"):
		national = number[1:]

	if national:
		return linked(f"({national[:3]}) {national[3:6]}-{national[6:]}", "+1" + national)

	# Incomplete or unrecognized numbers remain visible, but are not dialable.
	return {"display": main + suffix if extension else text, "href": ""}


def _text(value, limit: int = 140) -> str:
	if value is None or isinstance(value, (dict, list, tuple, set, bool)):
		return ""
	return str(value).strip()[:limit]


def _int(value, default: int) -> int:
	try:
		return int(str(value).strip())
	except (TypeError, ValueError):
		return default


def _date(value) -> str:
	text = _text(value, 20)
	if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", text):
		return ""
	try:
		parsed = date.fromisoformat(text)
	except ValueError:
		return ""
	return parsed.isoformat() if parsed.year < 9999 else ""


def normalized_phone_sql(column: str) -> str:
	d = f"REGEXP_REPLACE(COALESCE({column}, ''), '[^0-9]', '')"
	return f"(CASE WHEN LENGTH({d}) = 11 AND LEFT({d}, 1) = '1' THEN SUBSTRING({d}, 2) ELSE {d} END)"


SORT_FIELDS = {
	"name": "d.customer_name",
	"customer_group": "d.customer_group",
	"email": "d.email_id",
	"phone": normalized_phone_sql("d.phone"),
	"location": "NULLIF(CONCAT_WS(', ', d.city, d.province), '')",
	"last_purchase": "d.last_purchase",
	"created": "d.creation",
}


def normalize_params(params=None) -> dict:
	params = params or {}
	get = params.get
	sort = _text(get("sort"))
	direction = _text(get("dir")).lower()
	size = _int(get("page_size"), 50)
	result = {
		"q": _text(get("q")),
		"sort": sort if sort in SORT_FIELDS else "name",
		"dir": direction if direction in ("asc", "desc") else "asc",
		"page": min(max(_int(get("page"), 1), 1), 1000000),
		"page_size": size if size in PAGE_SIZES else 50,
	}
	for key in ("customer_group", "territory", "province"):
		result[key] = _text(get(key))
	for key in ("has_email", "has_phone"):
		value = _text(get(key)).lower()
		result[key] = value if value in ("yes", "no") else ""
	for key in ("created_from", "created_to", "last_purchase_from", "last_purchase_to"):
		result[key] = _date(get(key))
	return result


def _clean_sql(column: str) -> str:
	return (
		f"(CASE WHEN {column} IS NULL OR LOWER(TRIM({column})) IN ('', 'none', 'null', 'nan', 'undefined')"
		f" THEN NULL ELSE TRIM({column}) END)"
	)


def like(value: str) -> str:
	return "%" + value.replace("!", "!!").replace("%", "!%").replace("_", "!_") + "%"


UNRESTRICTED = "unrestricted"


def T(doctype: str) -> str:
	return f"`tab{doctype}`"


DEFAULT_SOURCES = {
	doctype: UNRESTRICTED
	for doctype in ("Contact", "Address", "Sales Invoice", "POS Invoice")
}


def permitted(alias: str, sources: dict, doctype: str) -> str:
	source = sources.get(doctype)
	if source == UNRESTRICTED:
		return "1 = 1"
	return f"{alias}.name IN ({source})"


def build_query(params=None, sources=None) -> dict:
	"""Build count and page queries.

	sources maps a related DocType to a permission-filtered SELECT generated by
	Frappe, or None when the user cannot read it. It never comes from the request.
	"""
	p = normalize_params(params)
	src = dict(DEFAULT_SOURCES if sources is None else sources)
	values: dict = {}

	def bind(value, prefix="v") -> str:
		key = f"{prefix}_{len(values)}"
		values[key] = value
		return f"%({key})s"

	has_purchases = bool(src.get("Sales Invoice") or src.get("POS Invoice"))

	def linked(doctype: str, customer_field: str) -> str:
		return f"""
			SELECT pc.name AS customer, pc.{customer_field} AS doc
			FROM {T("Customer")} pc
			WHERE pc.{customer_field} IS NOT NULL AND pc.{customer_field} != ''
			UNION
			SELECT dl.link_name AS customer, dl.parent AS doc
			FROM {T("Dynamic Link")} dl
			WHERE dl.link_doctype = 'Customer' AND dl.parenttype = {bind(doctype)}
		"""

	ctes = []
	joins = []
	phone = [_clean_sql("c.mobile_no")]
	email = [_clean_sql("c.email_id")]

	if src.get("Contact"):
		cp = f"""COALESCE({_clean_sql("ct.mobile_no")}, {_clean_sql("ct.phone")},
			(SELECT {_clean_sql("ph.phone")} FROM {T("Contact Phone")} ph
			 WHERE ph.parent = ct.name AND ph.parenttype = 'Contact'
			   AND {_clean_sql("ph.phone")} IS NOT NULL
			 ORDER BY ph.idx ASC LIMIT 1))"""
		ctes.append(f"contact_links AS ({linked('Contact', 'customer_primary_contact')})")
		ctes.append(f"""contact_values AS (
			SELECT cl.customer, {cp} AS phone, {_clean_sql("ct.email_id")} AS email,
				CASE WHEN cu.customer_primary_contact = ct.name THEN 0
				     WHEN ct.is_primary_contact = 1 THEN 1 ELSE 2 END AS priority,
				ct.creation, ct.name
			FROM contact_links cl
			JOIN {T("Customer")} cu ON cu.name = cl.customer
			JOIN {T("Contact")} ct ON ct.name = cl.doc
			WHERE {permitted("ct", src, "Contact")}
		)""")
		for cte, column in (("contact_phone", "phone"), ("contact_email", "email")):
			ctes.append(f"""{cte} AS (
				SELECT customer, {column} FROM (
					SELECT customer, {column}, ROW_NUMBER() OVER (
						PARTITION BY customer ORDER BY priority, creation, name) AS rn
					FROM contact_values WHERE {column} IS NOT NULL
				) x WHERE rn = 1
			)""")
		joins.extend([
			"LEFT JOIN contact_phone cp ON cp.customer = c.name",
			"LEFT JOIN contact_email ce ON ce.customer = c.name",
		])
		phone.append("cp.phone")
		email.append("ce.email")

	if src.get("Address"):
		cases = [
			f"WHEN UPPER(TRIM(a.state)) IN ({bind(code)}, {bind(name.upper())}) THEN {bind(name)}"
			for code, name in PROVINCES.items()
		]
		province = f"(CASE {' '.join(cases)} ELSE {_clean_sql('a.state')} END)"
		ctes.append(f"address_links AS ({linked('Address', 'customer_primary_address')})")
		ctes.append(f"""customer_address AS (
			SELECT customer, city, province, phone FROM (
				SELECT al.customer, {_clean_sql("a.city")} AS city, {province} AS province,
					{_clean_sql("a.phone")} AS phone,
					ROW_NUMBER() OVER (
						PARTITION BY al.customer ORDER BY
						CASE WHEN cu.customer_primary_address = a.name THEN 0
						     WHEN a.is_primary_address = 1 THEN 1 ELSE 2 END,
						a.creation, a.name) AS rn
				FROM address_links al
				JOIN {T("Customer")} cu ON cu.name = al.customer
				JOIN {T("Address")} a ON a.name = al.doc
				WHERE a.disabled = 0 AND {permitted("a", src, "Address")}
			) x WHERE rn = 1
		)""")
		joins.append("LEFT JOIN customer_address ad ON ad.customer = c.name")
		phone.append("ad.phone")
		location = "ad.city AS city, ad.province AS province"
	else:
		location = "NULL AS city, NULL AS province"

	sales = []
	for doctype in ("Sales Invoice", "POS Invoice"):
		if src.get(doctype):
			sales.append(f"""SELECT si.customer, si.posting_date
				FROM {T(doctype)} si
				WHERE si.docstatus = 1 AND si.is_return = 0
				  AND {permitted("si", src, doctype)}""")
	if sales:
		ctes.append(f"""purchases AS (
			SELECT customer, MAX(posting_date) AS last_purchase
			FROM ({' UNION ALL '.join(sales)}) s
			GROUP BY customer
		)""")
		joins.append("LEFT JOIN purchases pu ON pu.customer = c.name")
		purchase = "pu.last_purchase AS last_purchase"
	else:
		purchase = "NULL AS last_purchase"

	def coalesce(parts):
		return parts[0] if len(parts) == 1 else "COALESCE(" + ", ".join(parts) + ")"

	ctes.append(f"""directory AS (
		SELECT c.name,
			COALESCE({_clean_sql("c.customer_name")}, c.name) AS customer_name,
			c.customer_group, c.territory, c.creation,
			{coalesce(phone)} AS phone,
			{coalesce(email)} AS email_id,
			{location}, {purchase}
		FROM {T("Customer")} c
		{' '.join(joins)}
	)""")

	where = []
	q = p["q"]
	if q:
		pattern = bind(like(q), "search")
		matches = [
			f"{col} LIKE {pattern} ESCAPE '!'" for col in ("d.customer_name", "d.name", "d.email_id")
		]
		search_phone = q
		ext = _RFC_EXTENSION.match(q) or _EXTENSION.match(q)
		if ext:
			search_phone = ext.group("main").strip()
		if re.fullmatch(r"[+0-9().\-\s]+", search_phone):
			number = digits(search_phone)
			if len(number) == 11 and number.startswith("1"):
				number = number[1:]
			if number:
				phone_pattern = bind(like(number), "phone")
				matches.append(f"{normalized_phone_sql('d.phone')} LIKE {phone_pattern} ESCAPE '!'")
				if src.get("Contact"):
					matches.append(
						"EXISTS (SELECT 1 FROM contact_values cv WHERE cv.customer = d.name"
						f" AND {normalized_phone_sql('cv.phone')} LIKE {phone_pattern} ESCAPE '!')"
					)
		elif src.get("Contact"):
			matches.append(
				"EXISTS (SELECT 1 FROM contact_values cv WHERE cv.customer = d.name"
				f" AND cv.email LIKE {pattern} ESCAPE '!')"
			)
		where.append("(" + " OR ".join(matches) + ")")

	for key, column in (
		("customer_group", "d.customer_group"),
		("territory", "d.territory"),
		("province", "d.province"),
	):
		if p[key]:
			where.append(f"{column} = {bind(p[key], key)}")

	for key, column in (("has_email", "d.email_id"), ("has_phone", "d.phone")):
		if p[key] == "yes":
			where.append(f"({column} IS NOT NULL AND {column} != '')")
		elif p[key] == "no":
			where.append(f"({column} IS NULL OR {column} = '')")

	if p["created_from"]:
		where.append(f"d.creation >= {bind(p['created_from'])}")
	if p["created_to"]:
		end = date.fromisoformat(p["created_to"]) + timedelta(days=1)
		where.append(f"d.creation < {bind(end.isoformat())}")
	for key, operator in (("last_purchase_from", ">="), ("last_purchase_to", "<=")):
		if p[key]:
			where.append(
				f"d.last_purchase {operator} {bind(p[key])}" if has_purchases else "1 = 0"
			)

	with_sql = "WITH " + ",\n".join(ctes)
	condition = (" WHERE " + " AND ".join(where)) if where else ""
	sort = p["sort"]
	if sort == "last_purchase" and not has_purchases:
		sort = p["sort"] = "name"
	expression = SORT_FIELDS[sort]
	direction = "DESC" if p["dir"] == "desc" else "ASC"
	if sort in ("last_purchase", "created"):
		blank = f"({expression} IS NULL)"
	else:
		blank = f"({expression} IS NULL OR {expression} = '')"

	limit = bind(p["page_size"], "limit")
	offset = bind((p["page"] - 1) * p["page_size"], "offset")
	page_sql = (
		f"{with_sql}\nSELECT d.*, COUNT(*) OVER () AS total_count FROM directory d{condition}"
		f" ORDER BY {blank} ASC, {expression} {direction}, d.name ASC"
		f" LIMIT {limit} OFFSET {offset}"
	)
	return {
		"params": p,
		"with": with_sql,
		"sql": page_sql,
		"count_sql": f"{with_sql}\nSELECT COUNT(*) FROM directory d{condition}",
		"values": values,
		"limit_key": limit[2:-2],
		"offset_key": offset[2:-2],
	}
