"""Finding a product at the register by its SKU, any other code on the Item, or its name.

The database compares without letter case, so "ds" finds YYCL-DST-01 and DS-TTF-01.
"""

from __future__ import annotations

import frappe

# More codes ERPNext keeps on the Item itself.
ITEM_CODE_FIELDS = ("default_manufacturer_part_no", "customer_code")


def find_exact(query: str) -> str | None:
	"""The one product a full barcode, SKU or Product ID belongs to, which is what a scanner sends."""
	name = frappe.db.get_value("Item Barcode", {"barcode": query}, "parent") or frappe.db.get_value("Item", query, "name")
	if not name and frappe.get_meta("Item").has_field("product_id"):
		name = frappe.db.get_value("Item", {"product_id": query}, "name")
	return name


def find_items(query: str, limit: int = 20) -> list[str]:
	"""SKUs of products to sell, best match first: SKUs, then names, then the other codes."""
	words = [_escape(word) for word in query.split()[:6]]
	text = _escape(query)
	values = {
		"start": f"{text}%",
		"part": f"%-{text}%",  # the start of a part of the SKU
		"any": f"%{text}%",
		"word": f"% {text}%",
		"limit": limit,
	}
	values.update({f"w{i}": f"%{word}%" for i, word in enumerate(words)})
	names = " and ".join(f"(i.item_name like %(w{i})s or i.item_code like %(w{i})s)" for i in range(len(words)))

	meta = frappe.get_meta("Item")
	other = [f"i.`{field}` like %(any)s" for field in ITEM_CODE_FIELDS if meta.has_field(field)]
	other.append("i.name in (select parent from `tabItem Barcode` where barcode like %(any)s)")
	other.append("i.name in (select parent from `tabItem Supplier` where supplier_part_no like %(any)s)")

	rows = frappe.db.sql(
		f"""
		select i.item_code,
			case
				when i.item_code like %(start)s then 1
				when i.item_code like %(part)s then 2
				when i.item_name like %(start)s or i.item_name like %(word)s then 3
				when i.item_code like %(any)s then 4
				when {" or ".join(other)} then 5
				when {names} then 6
				when i.description like %(any)s then 7
			end as place
		from `tabItem` i
		where i.disabled = 0 and i.is_sales_item = 1 and i.has_variants = 0
		having place is not null
		order by place, i.item_code
		limit %(limit)s
		""",
		values,
	)
	return [row[0] for row in rows]


def _escape(text: str) -> str:
	return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
