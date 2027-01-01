"""Inventory counts at /inventory-count.

A manager plans or starts a count of one store: full (every product in the store's warehouse)
or partial (chosen suppliers, brands, item groups or products). Staff scan what is on the
shelves, on several computers at once, and every scan adds to the product's line. In the review
a Store Manager checks the differences and excludes products whose stock must stay as it is.
Completing the count sets the others to what was counted, with standard Stock Reconciliations.
Products nobody counted go to zero, unless they are excluded.

The store can stay open. Each line remembers what ERPNext expected at the moment it was
counted, and completing the count applies that *difference* to the stock of that moment.
So a sale after a product was counted is not undone.

Products that belong to someone else, such as consigned products, can need more than a stock
change. Another app takes them over with a hook that names a module:

	retail_inventory_count_handlers = ["my_app.inventory_count"]

with these functions:

	claim(item_codes) -> {item_code: owner name}    the products it takes over
	get_blocked(warehouse) -> why its products can't be counted in this store, or None
	post(count, lines) -> {item_code: {"voucher_type", "voucher_no", "note"}}

`post` gets the lines of one owner at a time when the count is completed, each with what was counted
and expected, `available_qty` (the stock now) and `new_qty` (what it should become). It either changes
the stock itself or creates a document that waits for approval. `note` is shown in the review.
"""

from contextlib import contextmanager

import frappe
from frappe import _
from frappe.utils import cint, flt, get_datetime, getdate, now_datetime

from retail_store.staff import can_count, has_any_role

COUNT = "Store Inventory Count"
LINE = "Store Inventory Count Line"
ENTRY = "Store Inventory Count Entry"

# Excludes products, completes a count and discards it.
COMPLETE_ROLES = {"Store Manager"}
MANAGER_ROLES = {"System Manager", "Store Manager", "Sales Store Manager", "Stock Manager"}

PAGE = 50
# Products that can be named one by one for a partial count.
MAX_ITEMS = 250
# Highest quantity for one product: catches a barcode scanned into a quantity field.
MAX_QTY = 100000
# ERPNext submits a Stock Reconciliation with more rows than this in the background, by itself.
BATCH = 100
# What a partial count can be made of: (key, DocType, field that is shown).
SCOPES = (("suppliers", "Supplier", "supplier_name"), ("brands", "Brand", "name"), ("item_groups", "Item Group", "name"))


# ---------------------------------------------------------------------------
# Access
# ---------------------------------------------------------------------------


def can_manage():
	return frappe.session.user != "Guest" and has_any_role(MANAGER_ROLES)


def can_complete():
	return frappe.session.user != "Guest" and has_any_role(COMPLETE_ROLES)


def require_counter():
	if not can_count():
		frappe.throw(_("Inventory counts are only available to store staff."), frappe.PermissionError)


def require_manager():
	if not can_manage():
		frappe.throw(_("Only store managers can do this."), frappe.PermissionError)


def require_completer():
	if not can_complete():
		frappe.throw(_("Only someone with the role Store Manager can do this."), frappe.PermissionError)


# ---------------------------------------------------------------------------
# The list of counts
# ---------------------------------------------------------------------------


@frappe.whitelist()
def get_boot():
	require_counter()
	return {
		"can_manage": can_manage(),
		"can_complete": can_complete(),
		"now": now_datetime().strftime("%Y-%m-%dT%H:%M"),
		"stores": frappe.get_all(
			"Store Outlets", filters={"warehouse": ["is", "set"]}, pluck="name", order_by="name", limit_page_length=0
		),
	}


def _tab_filters(tab):
	now = now_datetime()
	return {
		"due": "(status in ('Counting', 'Updating Stock') or (status = 'Scheduled' and start_at <= %(now)s))",
		"upcoming": "(status = 'Scheduled' and start_at > %(now)s)",
		"completed": "status = 'Completed'",
		"cancelled": "status = 'Cancelled'",
	}.get(tab) or frappe.throw(_("Unknown list.")), {"now": now}


@frappe.whitelist()
def list_counts(tab="due", search=None, store=None, from_date=None, to_date=None, start=0):
	require_counter()
	condition, values = _tab_filters(tab)
	if (search or "").strip():
		condition += " and title like %(search)s"
		values["search"] = f"%{search.strip()}%"
	if store:
		condition += " and store = %(store)s"
		values["store"] = store
	if from_date:
		condition += " and start_at >= %(from_date)s"
		values["from_date"] = getdate(from_date)
	if to_date:
		condition += " and start_at < %(to_date)s"
		values["to_date"] = frappe.utils.add_days(getdate(to_date), 1)
	rows = frappe.db.sql(
		f"""select name, title, store, status, count_type, start_at, completed_on from `tab{COUNT}`
		where {condition} order by start_at {"asc" if tab == "upcoming" else "desc"}, name desc
		limit %(limit)s offset %(start)s""",
		{**values, "limit": PAGE + 1, "start": cint(start)},
		as_dict=True,
	)
	totals = {}
	for key in ("due", "upcoming"):
		condition, values = _tab_filters(key)
		totals[key] = frappe.db.sql(f"select count(*) from `tab{COUNT}` where {condition}", values)[0][0]
	return {"rows": rows[:PAGE], "more": len(rows) > PAGE, "totals": totals}


# ---------------------------------------------------------------------------
# Planning and starting a count
# ---------------------------------------------------------------------------


@frappe.whitelist()
def search_selection(text):
	"""Suppliers, brands, item groups and products for a partial count."""
	require_manager()
	text = (text or "").strip()
	if not text:
		return []
	found = []
	for key, doctype, field in SCOPES:
		for row in frappe.get_all(
			doctype, or_filters=[["name", "like", _like(text)], [field, "like", _like(text)]],
			fields=["name", f"{field} as label"], order_by="name", limit_page_length=6,
		):  # fmt: skip
			found.append({"kind": key, "value": row.name, "label": row.label or row.name})
	for item in find_items(text)[0][:10]:
		if not _refusal(item):
			found.append({"kind": "items", "value": item.name, "label": item.item_name, "sku": item.name})
	return found


@frappe.whitelist(methods=["POST"])
def read_skus(text):
	"""Products for pasted SKUs or barcodes, with those that can't be counted."""
	require_manager()
	codes = list(dict.fromkeys(filter(None, (c.strip() for c in (text or "").replace(",", "\n").replace("\t", "\n").splitlines()))))
	if len(codes) > MAX_ITEMS:
		frappe.throw(_("Paste up to {0} SKUs at once.").format(MAX_ITEMS))
	found, unknown = [], []
	for code in codes:
		item = find_exact(code)[0]
		if item and not _refusal(item):
			found.append({"kind": "items", "value": item.name, "label": item.item_name, "sku": item.name})
		else:
			unknown.append(code)
	return {"found": found, "unknown": unknown}


def read_selection(selection):
	selection = frappe.parse_json(selection) or {}
	clean = {}
	for key in [scope[0] for scope in SCOPES] + ["items"]:
		values = list(dict.fromkeys(str(value) for value in selection.get(key) or []))
		if values:
			clean[key] = values
	if len(clean.get("items", [])) > MAX_ITEMS:
		frappe.throw(_("Name up to {0} products. For more, choose a supplier, brand or item group.").format(MAX_ITEMS))
	return clean


def _products_sql(doc, columns):
	"""The products a count covers.

	Full: every product that keeps stock, also one the store's warehouse has no stock record of
	(its expected quantity is then 0). A product that never moved in this warehouse has no Bin,
	and it still has to be counted: it may be on the shelf, or it may be missing.
	A disabled product is left out, unless this warehouse has a stock record of it (it may still
	be in stock, and completing the count would otherwise never look at it), or unless the count
	includes inactive products.
	Partial: the products of the chosen suppliers, brands and item groups that this warehouse has a
	stock record of, and every product named one by one.
	Batch and serial numbers are counted per number in the Desk, so those products are left out.
	"""
	in_store = "exists (select 1 from `tabBin` bin where bin.item_code = item.name and bin.warehouse = %(warehouse)s)"
	values = {"warehouse": doc.warehouse}
	if doc.count_type == "Full":
		covered = "1 = 1" if cint(doc.include_inactive) else f"(item.disabled = 0 or {in_store})"
	else:
		selection, parts = read_selection(doc.selection), []
		if selection.get("suppliers"):
			parts.append("""(exists (select 1 from `tabItem Supplier` s where s.parent = item.name and s.supplier in %(suppliers)s)
				or exists (select 1 from `tabItem Default` d where d.parent = item.name and d.default_supplier in %(suppliers)s))""")
			values["suppliers"] = selection["suppliers"]
		if selection.get("brands"):
			parts.append("item.brand in %(brands)s")
			values["brands"] = selection["brands"]
		if selection.get("item_groups"):
			parts.append("""exists (select 1 from `tabItem Group` own join `tabItem Group` chosen on own.lft between chosen.lft and chosen.rgt
				where own.name = item.item_group and chosen.name in %(item_groups)s)""")
			values["item_groups"] = selection["item_groups"]
		covered = f"({in_store} and ({' or '.join(parts)}))" if parts else "1 = 0"
		if selection.get("items"):
			covered = f"({covered} or item.name in %(items)s)"
			values["items"] = selection["items"]
	# A full count decides about disabled products above. A partial count leaves them out unless asked.
	active = "" if doc.count_type == "Full" or cint(doc.include_inactive) else "and item.disabled = 0"
	return frappe.db.sql(
		f"""select {columns} from `tabItem` item
		where item.is_stock_item = 1 and item.has_variants = 0 {active} and {covered}""",
		values,
		as_dict=True,
	)


PLAIN = "item.has_batch_no = 0 and item.has_serial_no = 0"


def _read_plan(store, count_type, include_inactive, selection):
	warehouse = frappe.db.get_value("Store Outlets", store, "warehouse") if store else None
	if not store or not frappe.db.exists("Store Outlets", store):
		frappe.throw(_("Choose the store."))
	if not warehouse:
		frappe.throw(_("{0} has no warehouse yet. Set it on the store first.").format(store))
	if count_type not in ("Full", "Partial"):
		frappe.throw(_("Choose a partial or a full count."))
	return frappe._dict(
		store=store, warehouse=warehouse, count_type=count_type, include_inactive=cint(include_inactive),
		selection=frappe.as_json(read_selection(selection)) if count_type == "Partial" else None,
	)  # fmt: skip


@frappe.whitelist(methods=["POST"])
def preview_count(store, count_type="Full", include_inactive=0, selection=None):
	"""How many products a count would have."""
	require_manager()
	row = _products_sql(
		_read_plan(store, count_type, include_inactive, selection),
		f"coalesce(sum({PLAIN}), 0) as products, coalesce(sum(not ({PLAIN})), 0) as tracked",
	)[0]
	return {"products": cint(row.products), "tracked": cint(row.tracked)}


@frappe.whitelist(methods=["POST"])
def create_count(store, count_type="Full", start_at=None, title=None, include_inactive=0, selection=None, hide_expected=0, start=0):
	require_manager()
	plan = _read_plan(store, count_type, include_inactive, selection)
	if count_type == "Partial" and not read_selection(plan.selection):
		frappe.throw(_("Add at least one supplier, brand, item group or product to count."))
	start_at = now_datetime() if cint(start) or not start_at else get_datetime(start_at)
	doc = frappe.get_doc({
		"doctype": COUNT,
		**plan,
		"title": ((title or "").strip() or f"{store} - {frappe.format(start_at, 'Datetime')}")[:140],
		"company": frappe.db.get_value("Warehouse", plan.warehouse, "company"),
		"status": "Scheduled",
		"start_at": start_at,
		"hide_expected": cint(hide_expected),
	}).insert(ignore_permissions=True)
	if cint(start):
		start_count(doc.name)
	return doc.name


@frappe.whitelist(methods=["POST"])
def start_count(name):
	"""Load the products and open the count. Staff may start a count that a manager planned."""
	require_counter()
	doc = get_doc(name, "Scheduled", lock=True)
	rows = _products_sql(doc, f"item.name, item.item_name, {PLAIN} as plain")
	rows = [row for row in rows if row.plain]
	if not rows and doc.count_type == "Partial":
		frappe.throw(_("None of the chosen products are in this store."))
	now = now_datetime()
	# One insert per chunk, not one save per product: a full count can have about 19,000 products.
	fields = ["name", "creation", "modified", "owner", "modified_by", "inventory_count", "item_code", "item_name"]
	for start in range(0, len(rows), 1000):
		frappe.db.bulk_insert(
			LINE,
			fields,
			[
				(frappe.generate_hash(length=16), now, now, frappe.session.user, frappe.session.user, name, row.name, row.item_name)
				for row in rows[start : start + 1000]
			],
		)
	frappe.db.set_value(COUNT, name, {"status": "Counting", "start_at": min(now, get_datetime(doc.start_at))})


def get_doc(name, status=None, lock=False):
	"""The count. `lock` makes everyone who changes the same count wait for each other."""
	doc = frappe.db.get_value(COUNT, name, "*", as_dict=True, for_update=lock)
	if not doc:
		frappe.throw(_("This count doesn't exist."), frappe.DoesNotExistError)
	if status and doc.status != status:
		frappe.throw(_("This count can't be changed now. Its status is {0}.").format(_(doc.status)))
	return doc


@frappe.whitelist()
def get_count(name):
	require_counter()
	doc = get_doc(name)
	manager = can_manage()
	total = frappe.db.sql(
		f"""select count(*) as products, coalesce(sum(line.counted), 0) as counted, coalesce(sum(line.counted_qty), 0) as pieces,
			coalesce(sum(item.disabled = 1), 0) as inactive,
			coalesce(sum(item.disabled = 1 and line.counted = 1), 0) as inactive_counted
		from `tab{LINE}` line left join `tabItem` item on item.name = line.item_code
		where line.inventory_count = %s""",
		name,
		as_dict=True,
	)[0]
	return {
		"name": doc.name,
		"title": doc.title,
		"store": doc.store,
		"status": doc.status,
		"count_type": doc.count_type,
		"start_at": doc.start_at,
		"include_inactive": doc.include_inactive,
		"hide_expected": doc.hide_expected,
		"selection": read_selection(doc.selection),
		"error": doc.error if manager else None,
		"completed_on": doc.completed_on,
		"completed_by": frappe.utils.get_fullname(doc.completed_by) if doc.completed_by else None,
		"can_manage": manager,
		"can_complete": can_complete(),
		"show_expected": shows_expected(doc),
		"products": cint(total.products),
		"counted": cint(total.counted),
		"pieces": flt(total.pieces),
		# So the counting page can show how many products its "Show inactive products" box hides.
		"inactive": cint(total.inactive),
		"inactive_counted": cint(total.inactive_counted),
	}


def shows_expected(doc):
	return bool(can_manage() or not cint(doc.hide_expected))


@frappe.whitelist(methods=["POST"])
def cancel_count(name):
	"""Stop a count without changing stock. What was counted stays readable."""
	require_completer()
	doc = get_doc(name, lock=True)
	if doc.status not in ("Scheduled", "Counting"):
		frappe.throw(_("This count can't be cancelled any more."))
	if frappe.db.exists(LINE, {"inventory_count": name, "voucher_no": ["is", "set"]}):
		frappe.throw(_("Part of this count already changed stock, so it can't be cancelled. Complete it instead."))
	frappe.db.set_value(COUNT, name, {"status": "Cancelled", "error": None})


def get_available(item_codes, warehouse, for_update=False):
	"""{item_code: (actual stock, stock less the sales of tills that are still open)}.

	ERPNext moves the stock of a POS Invoice only when its till is closed, but the product
	has already left the shelf.
	"""
	from erpnext.accounts.doctype.pos_invoice.pos_invoice import get_pos_reserved_qty_map

	item_codes = list(item_codes)
	if not item_codes:
		return {}
	actual = dict(
		frappe.db.sql(
			f"""select item_code, actual_qty from `tabBin`
			where warehouse = %s and item_code in %s {"for update" if for_update else ""}""",
			(warehouse, item_codes),
		)
	)
	reserved = get_pos_reserved_qty_map(set(item_codes), {warehouse})
	return {
		code: (flt(actual.get(code)), flt(flt(actual.get(code)) - flt(reserved.get((code, warehouse))), 6))
		for code in item_codes
	}


# ---------------------------------------------------------------------------
# Counting
# ---------------------------------------------------------------------------


ITEM_FIELDS = ["name", "item_name", "stock_uom", "is_stock_item", "has_variants", "has_batch_no", "has_serial_no", "disabled"]


def _like(text):
	return "%" + text.replace("\\", "\\\\").replace("%", r"\%").replace("_", r"\_") + "%"


def find_exact(text):
	"""(item, pieces per scan) for a barcode or SKU, or (None, 1)."""
	text = (text or "").strip()
	if not text:
		return None, 1
	barcode = frappe.db.get_value("Item Barcode", {"barcode": text, "parenttype": "Item"}, ["parent", "uom"], as_dict=True)
	code = barcode.parent if barcode else frappe.db.get_value("Item", text, "name")
	if not code:
		return None, 1
	pieces = 1
	if barcode and barcode.uom:
		pieces = flt(frappe.db.get_value("UOM Conversion Detail", {"parent": code, "uom": barcode.uom}, "conversion_factor")) or 1
	return frappe.db.get_value("Item", code, ITEM_FIELDS, as_dict=True), pieces


def find_items(text):
	"""(items, pieces per scan, whether it is one exact product)."""
	item, pieces = find_exact(text)
	if item:
		return [item], pieces, True
	text = (text or "").strip()
	if not text:
		return [], 1, False
	rows = frappe.get_all(
		"Item",
		filters={"has_variants": 0, "is_stock_item": 1},
		or_filters=[["name", "like", _like(text)], ["item_name", "like", _like(text)]],
		fields=ITEM_FIELDS,
		order_by="disabled, item_name",
		limit_page_length=20,
	)
	return rows, 1, False


@frappe.whitelist()
def find_products(name, text):
	"""Products for the search box. `exact` is set for a barcode or SKU."""
	require_counter()
	get_doc(name)
	items, _pieces, exact = find_items(text)
	return {"exact": exact, "rows": [{"item_code": i.name, "item_name": i.item_name, "inactive": i.disabled} for i in items]}


@frappe.whitelist(methods=["POST"])
def add_count(name, scan_id, text=None, item_code=None, qty=1, add_product=0):
	"""Add `qty` to a product's line. Scans of several computers wait for each other, so they add up.

	`text` is a scanned barcode or SKU, `item_code` a product chosen from the search. Returns
	{"choices"} when the text isn't one exact product, and {"not_included"} for a product that a
	partial count doesn't have, until `add_product` is set.
	"""
	require_counter()
	doc = get_doc(name, "Counting", lock=True)
	if item_code:
		item, pieces = frappe.db.get_value("Item", item_code, ITEM_FIELDS, as_dict=True), 1
	else:
		item, pieces = find_exact(text)
		if not item:
			return {"choices": find_products(name, text)["rows"]}
	if not item:
		frappe.throw(_("Product {0} doesn't exist.").format(item_code))
	refusal = _refusal(item)
	if refusal:
		frappe.throw(refusal)

	line = _lock_line(name, item.name)
	if not line and doc.count_type == "Partial" and not cint(add_product):
		return {"not_included": {"item_code": item.name, "item_name": item.item_name}}
	entry = _write_entry(doc, item, line, _read_qty(qty) * pieces, scan_id)
	return {"entry": entry, "line": _get_line(doc, item.name)}


@frappe.whitelist(methods=["POST"])
def set_counted(name, item_code, qty, scan_id):
	"""Type the counted quantity of a line. Kept as one more entry with the difference."""
	require_counter()
	doc = get_doc(name, "Counting", lock=True)
	line = _lock_line(name, item_code)
	if not line:
		frappe.throw(_("This product isn't in the count."))
	item = frappe.db.get_value("Item", item_code, ITEM_FIELDS, as_dict=True)
	entry = _write_entry(doc, item, line, _read_qty(qty) - flt(line.counted_qty), scan_id, exact=True)
	return {"entry": entry, "line": _get_line(doc, item_code)}


@frappe.whitelist(methods=["POST"])
def remove_entry(name, entry):
	"""Take one scan back. Staff remove their own, managers anyone's."""
	require_counter()
	doc = get_doc(name, "Counting", lock=True)
	row = frappe.db.get_value(
		ENTRY, {"name": entry, "inventory_count": name}, ["name", "item_code", "qty", "counted_by"], as_dict=True, for_update=True
	)
	if not row:
		return {}
	if row.counted_by != frappe.session.user:
		require_manager()
	line = _lock_line(name, row.item_code)
	_check_open(line, row.item_code)
	frappe.db.delete(ENTRY, {"name": row.name})
	left = cint(line.entry_count) - 1
	if left <= 0:
		_reset_line(line.name)
	else:
		counted = flt(flt(line.counted_qty) - flt(row.qty), 6)
		if counted < 0:
			frappe.throw(_("Later entries depend on this one. Type the right quantity on the product's line instead."))
		frappe.db.set_value(LINE, line.name, {"counted_qty": counted, "entry_count": left, "error": None})
	return {"line": _get_line(doc, row.item_code)}


@frappe.whitelist(methods=["POST"])
def count_again(name, item_code):
	"""Back to not counted, which is not the same as counted zero."""
	require_counter()
	doc = get_doc(name, "Counting", lock=True)
	line = _lock_line(name, item_code)
	if not line:
		return
	_check_open(line, item_code)
	frappe.db.delete(ENTRY, {"inventory_count": name, "item_code": item_code})
	_reset_line(line.name)
	return {"line": _get_line(doc, item_code)}


def _reset_line(line):
	frappe.db.set_value(LINE, line, {
		"counted": 0, "counted_qty": 0, "expected_qty": 0, "entry_count": 0, "stock_moved": 0,
		"counted_by": None, "counted_at": None, "error": None,
	})  # fmt: skip


def _lock_line(name, item_code):
	return frappe.db.get_value(
		LINE, {"inventory_count": name, "item_code": item_code},
		["name", "counted", "counted_qty", "expected_qty", "stock_moved", "entry_count", "posted"],
		as_dict=True, for_update=True,
	)  # fmt: skip


def _check_open(line, item_name):
	if line.posted:
		frappe.throw(_("{0} was already completed in this count.").format(item_name))


def _write_entry(doc, item, line, qty, scan_id, exact=False):
	"""One entry and its line. `exact`: the whole quantity was typed, so earlier scans don't matter."""
	scan_id = str(scan_id or "").strip()
	if not scan_id or len(scan_id) > 100:
		frappe.throw(_("The page is out of date. Load it again."))
	if line:
		_check_open(line, item.item_name)
	_check_other_counts(doc, item)
	qty = flt(qty, 6)
	counted = flt(flt(line.counted_qty if line else 0) + qty, 6)
	if counted < 0:
		frappe.throw(_("A counted quantity can't be below zero."))
	if counted > MAX_QTY or abs(qty) > MAX_QTY:
		frappe.throw(_("{0} is too many pieces. Was a barcode scanned as the quantity?").format(f"{max(counted, abs(qty)):g}"))
	if counted != int(counted) and frappe.db.get_value("UOM", item.stock_uom, "must_be_whole_number"):
		frappe.throw(_("{0} is counted in whole numbers.").format(item.item_name))

	try:
		entry = frappe.get_doc({
			"doctype": ENTRY, "inventory_count": doc.name, "item_code": item.name, "item_name": item.item_name,
			"qty": qty, "counted_by": frappe.session.user, "scan_id": scan_id,
		}).insert(ignore_permissions=True)  # fmt: skip
	except (frappe.UniqueValidationError, frappe.DuplicateEntryError):
		# The answer to this scan got lost and the browser sent it again.
		frappe.clear_messages()
		return None

	expected = get_available([item.name], doc.warehouse)[item.name][1]
	again = line and line.counted and not exact
	values = {
		"counted": 1,
		"counted_qty": counted,
		"expected_qty": expected,
		"entry_count": cint(line.entry_count if line else 0) + 1,
		"counted_by": frappe.session.user,
		"counted_at": now_datetime(),
		"error": None,
		# Sold or received between two scans: nobody can tell which pieces were counted already.
		"stock_moved": cint(bool(again and (line.stock_moved or flt(line.expected_qty) != expected))),
	}
	if line:
		frappe.db.set_value(LINE, line.name, values)
	else:
		frappe.get_doc({
			"doctype": LINE, "inventory_count": doc.name, "item_code": item.name, "item_name": item.item_name, **values,
		}).insert(ignore_permissions=True)  # fmt: skip
	return {"name": entry.name, "item_code": item.name, "item_name": item.item_name, "qty": qty}


def _read_qty(value):
	try:
		qty = float(str(value).strip())
	except ValueError:
		qty = None
	if qty is None or qty != qty or abs(qty) == float("inf"):
		frappe.throw(_("Enter the quantity as a number."))
	return qty


def _refusal(item):
	"""Why a product can't be counted here, or None."""
	if item.has_variants:
		return _("{0} has options, such as sizes. Count each option.").format(item.item_name)
	if not item.is_stock_item:
		return _("{0} doesn't keep stock.").format(item.item_name)
	if item.has_batch_no or item.has_serial_no:
		return _("{0} has batch or serial numbers. Count it in the Desk with a Stock Reconciliation.").format(item.item_name)


def _check_other_counts(doc, item):
	"""Two open counts would each correct the same difference."""
	other = frappe.db.sql(
		f"""select other.title from `tab{LINE}` line join `tab{COUNT}` other on other.name = line.inventory_count
		where line.item_code = %s and line.counted = 1 and line.posted = 0 and other.name != %s and other.warehouse = %s
			and other.status in ('Counting', 'Updating Stock') limit 1""",
		(item.name, doc.name, doc.warehouse),
	)
	if other:
		frappe.throw(_("{0} is already counted in another open count of this store: {1}.").format(item.item_name, other[0][0]))


@frappe.whitelist()
def my_entries(name):
	"""The last products this person counted."""
	require_counter()
	return frappe.get_all(
		ENTRY,
		filters={"inventory_count": name, "counted_by": frappe.session.user},
		fields=["name", "item_code", "item_name", "qty"],
		order_by="creation desc",
		limit_page_length=20,
	)


def _get_line(doc, item_code):
	return _select_lines(doc, "and line.item_code = %(item_code)s", item_code=item_code)[0]


def _select_lines(doc, condition="", order="line.item_name, line.item_code", limit=1, start=0, **values):
	rows = frappe.db.sql(
		f"""select line.item_code, line.item_name, line.counted, line.counted_qty, line.expected_qty, line.stock_moved,
			line.counted_by, line.counted_at, line.excluded, line.owner_name, line.handler, line.posted,
			line.voucher_type, line.voucher_no, line.error, item.image, item.disabled as inactive
		from `tab{LINE}` line left join `tabItem` item on item.name = line.item_code
		where line.inventory_count = %(count)s {condition} order by {order} limit %(limit)s offset %(start)s""",
		{"count": doc.name, "limit": limit, "start": start, **values},
		as_dict=True,
	)
	manager, show = can_manage(), shows_expected(doc)
	waiting = [row.item_code for row in rows if not row.counted]
	available = get_available(waiting, doc.warehouse) if show and doc.status == "Counting" else {}
	names = {}
	for row in rows:
		if row.counted_by:
			if row.counted_by not in names:
				names[row.counted_by] = frappe.utils.get_fullname(row.counted_by)
			row.counted_by = names[row.counted_by]
		if not (row.image or "").startswith(("/files/", "/assets/", "https://")):
			row.image = None
		if not row.counted:
			row.counted_qty = None
			row.expected_qty = available[row.item_code][1] if row.item_code in available else None
		row.difference = flt(row.counted_qty - flt(row.expected_qty), 6) if row.counted else None
		if not manager:
			for key in ("owner_name", "handler", "voucher_type", "voucher_no", "error", "excluded"):
				del row[key]
		if not show:
			for key in ("expected_qty", "difference", "stock_moved"):
				del row[key]
	return rows


@frappe.whitelist()
def list_lines(name, view="all", search=None, start=0, show_inactive=1):
	"""One page of the counting list.

	show_inactive only changes what this list shows. A hidden inactive product stays in the
	count: it can be scanned, and the review and completing the count still include it.
	The default shows everything, so callers that don't ask keep the old list.
	"""
	require_counter()
	doc = get_doc(name)
	condition = {"all": "", "counted": "and line.counted = 1", "uncounted": "and line.counted = 0"}.get(view)
	if condition is None:
		frappe.throw(_("Unknown list."))
	order = "line.counted_at desc, line.item_code" if view == "counted" else "line.item_name, line.item_code"
	values = {}
	if (search or "").strip():
		condition += " and (line.item_name like %(search)s or line.item_code like %(search)s)"
		values["search"] = _like(search.strip())
	if not cint(show_inactive):
		condition += " and coalesce(item.disabled, 0) = 0"
	rows = _select_lines(doc, condition, order, limit=PAGE + 1, start=cint(start), **values)
	return {"rows": rows[:PAGE], "more": len(rows) > PAGE}


# ---------------------------------------------------------------------------
# Review
# ---------------------------------------------------------------------------


def get_handlers():
	return [frappe.get_module(path) for path in frappe.get_hooks("retail_inventory_count_handlers")]


def claim(item_codes):
	"""{item_code: (handler module name, owner name)} for the products of other owners."""
	claimed = {}
	item_codes = list(item_codes)
	if item_codes:
		for handler in get_handlers():
			for code, owner in handler.claim(item_codes).items():
				claimed.setdefault(code, (handler.__name__, owner))
	return claimed


TABS = {
	"uncounted": lambda row: not row.counted and not row.excluded,
	"unmatched": lambda row: not row.excluded and bool(row.difference),
	"matched": lambda row: not row.excluded and row.counted and not row.difference,
	"excluded": lambda row: row.excluded,
	"all": lambda row: True,
}


def _review_rows(doc):
	"""Every line with `difference` and `cost`. A product nobody counted counts as zero."""
	rows = frappe.db.sql(
		f"""select line.name, line.item_code, line.item_name, line.counted, line.counted_qty, line.expected_qty, line.excluded,
			line.stock_moved, line.posted, line.handler, line.owner_name, line.error, line.voucher_no,
			coalesce(nullif(bin.valuation_rate, 0), item.valuation_rate, 0) as rate, item.image, item.disabled as inactive
		from `tab{LINE}` line
		left join `tabItem` item on item.name = line.item_code
		left join `tabBin` bin on bin.item_code = line.item_code and bin.warehouse = %s
		where line.inventory_count = %s order by line.item_name, line.item_code""",
		(doc.warehouse, doc.name),
		as_dict=True,
	)
	live = [row.item_code for row in rows if not row.counted and not row.posted] if doc.status == "Counting" else []
	available = get_available(live, doc.warehouse)
	for row in rows:
		if row.item_code in available:
			row.expected_qty = available[row.item_code][1]
		row.difference = flt(flt(row.counted_qty) - flt(row.expected_qty), 6)
		row.cost = flt(row.difference * flt(row.rate), 2)
	return rows


@frappe.whitelist()
def get_review(name, tab="unmatched", search=None, start=0):
	require_manager()
	doc = get_doc(name)
	if tab not in TABS:
		frappe.throw(_("Unknown list."))
	everything = _review_rows(doc)
	rows = [row for row in everything if TABS[tab](row)]
	search = (search or "").strip().lower()
	if search:
		rows = [row for row in rows if search in (row.item_name or "").lower() or search in row.item_code.lower()]
	page = rows[cint(start) : cint(start) + PAGE]
	owners = claim(row.item_code for row in page if not row.owner_name)
	for row in page:
		row.owner_name = row.owner_name or (owners.get(row.item_code) or [None, None])[1]
		if not (row.image or "").startswith(("/files/", "/assets/", "https://")):
			row.image = None
	return {
		"rows": page,
		"more": len(rows) > cint(start) + PAGE,
		"totals": {key: sum(1 for row in everything if test(row)) for key, test in TABS.items()},
		"units": flt(sum(row.difference for row in rows), 6),
		"cost": flt(sum(row.cost for row in rows), 2),
		"currency": frappe.db.get_value("Company", doc.company, "default_currency"),
		"counted": sum(1 for row in everything if row.counted),
		# Of the products nobody counted, those whose stock changes.
		"to_zero": sum(1 for row in everything if TABS["uncounted"](row) and row.difference and not row.posted),
		# Of those, the inactive ones. The counting page may hide them, but completing sets them to 0 too.
		"inactive_to_zero": sum(
			1 for row in everything if TABS["uncounted"](row) and row.difference and not row.posted and row.inactive
		),
		"moved": sum(1 for row in everything if row.stock_moved and not row.excluded and not row.posted),
		"tracked": count_tracked(doc) if doc.status == "Counting" else 0,
		"blocked": get_blocked(doc) if doc.status == "Counting" else [],
		"documents": get_documents(name),
	}


def count_tracked(doc):
	row = _products_sql(doc, f"coalesce(sum(not ({PLAIN})), 0) as tracked")[0]
	return cint(row.tracked)


def get_documents(name):
	"""The stock documents this count made: [{"doctype", "name", "docstatus"}]. A deleted one is left out."""
	made = {}
	for row in frappe.get_all(
		LINE,
		filters={"inventory_count": name, "voucher_no": ["is", "set"]},
		fields=["voucher_type", "voucher_no"],
		distinct=True,
		order_by="voucher_type desc, voucher_no",
		limit_page_length=0,
	):
		made.setdefault(row.voucher_type, []).append(row.voucher_no)
	return [
		{"doctype": doctype, "name": row.name, "docstatus": row.docstatus}
		for doctype, names in made.items()
		for row in frappe.get_all(
			doctype, filters={"name": ["in", names]}, fields=["name", "docstatus"], order_by="name", limit_page_length=0
		)
	]


def get_blocked(doc):
	"""Products of other apps that can't be counted in this store: [{"handler", "reason", "products"}]."""
	blocked = []
	for handler in get_handlers():
		reason = handler.get_blocked(doc.warehouse)
		if reason and (products := len(_find_owned(doc, handler))):
			blocked.append({"handler": handler.__name__, "reason": reason, "products": products})
	return blocked


def _find_owned(doc, handler):
	"""The lines, still in the count, of the products that this handler takes over."""
	lines = frappe.get_all(
		LINE,
		filters={"inventory_count": doc.name, "posted": 0, "excluded": 0},
		fields=["name", "item_code"],
		limit_page_length=0,
	)
	owned = handler.claim([line.item_code for line in lines]) if lines else {}
	return [line.name for line in lines if line.item_code in owned]


@frappe.whitelist(methods=["POST"])
def exclude(name, excluded=1, item_code=None, tab=None, search=None, handler=None):
	"""Leave the stock of one product, of a whole list, or of all products of another app as it is."""
	require_completer()
	doc = get_doc(name, "Counting", lock=True)
	if item_code:
		names = frappe.get_all(LINE, filters={"inventory_count": name, "item_code": item_code, "posted": 0}, pluck="name")
	elif handler:
		names = [line for module in get_handlers() if module.__name__ == handler for line in _find_owned(doc, module)]
	elif tab in TABS:
		search = (search or "").strip().lower()
		names = [
			row.name
			for row in _review_rows(doc)
			if TABS[tab](row)
			and not row.posted
			and (not search or search in (row.item_name or "").lower() or search in row.item_code.lower())
		]
	else:
		frappe.throw(_("Choose the products."))
	for start in range(0, len(names), 1000):
		frappe.db.set_value(LINE, {"name": ["in", names[start : start + 1000]]}, "excluded", cint(bool(cint(excluded))))
	return len(names)


# ---------------------------------------------------------------------------
# Completing
# ---------------------------------------------------------------------------


@frappe.whitelist(methods=["POST"])
def complete_count(name, to_zero=0):
	"""Set the stock to what was counted. `to_zero` is the number of products the person agreed to set to zero."""
	require_completer()
	doc = get_doc(name, "Counting", lock=True)
	rows = [row for row in _review_rows(doc) if not row.excluded and not row.posted]
	if not frappe.db.exists(LINE, {"inventory_count": name, "counted": 1}):
		frappe.throw(_("Nothing was counted yet."))
	zeroed = sum(1 for row in rows if not row.counted and row.difference)
	if zeroed > cint(to_zero):
		frappe.throw(
			_("{0} products that nobody counted would be set to 0 now. Check the review again, then complete the count.").format(zeroed)
		)
	for blocked in get_blocked(doc):
		frappe.throw(_("{0} Or exclude these {1} products first.").format(blocked["reason"], blocked["products"]))
	frappe.db.set_value(COUNT, name, {"status": "Updating Stock", "completed_by": frappe.session.user, "error": None})
	if len(rows) > BATCH:
		_enqueue_post(name)
		return {"queued": True}
	post_count(name)
	return {"queued": False}


def _enqueue_post(name):
	frappe.enqueue(
		"retail_store.inventory_count.post_count", queue="long", timeout=3600, enqueue_after_commit=True,
		job_id=f"inventory-count-{name}", deduplicate=True, name=name,
	)  # fmt: skip


@frappe.whitelist(methods=["POST"])
def continue_update(name):
	"""Start the stock update again when its background job was stopped, for example by a restart."""
	from frappe.utils.background_jobs import is_job_enqueued

	require_completer()
	get_doc(name, "Updating Stock")
	if is_job_enqueued(f"inventory-count-{name}"):
		frappe.throw(_("The stock is still being updated."))
	_enqueue_post(name)


def post_count(name):
	"""Post in batches and commit each one, so a stopped job goes on where it was."""
	doc = get_doc(name, "Updating Stock", lock=True)
	try:
		freeze_uncounted(doc)
		mark_owners(doc)
		frappe.db.commit()  # nosemgrep: every batch is final
		while True:
			doc = get_doc(name, "Updating Stock", lock=True)
			lines = frappe.get_all(
				LINE,
				filters={"inventory_count": name, "posted": 0, "excluded": 0, "handler": ["is", "not set"]},
				fields=["name", "item_code", "item_name", "counted_qty", "expected_qty", "counted_at"],
				order_by="item_code",
				limit_page_length=BATCH,
			)
			if not lines:
				break
			post_own_lines(doc, lines)
			frappe.db.commit()  # nosemgrep
		while doc := post_next_owner(name):
			frappe.db.commit()  # nosemgrep
	except Exception as error:
		frappe.db.rollback()
		message = frappe.utils.strip_html(str(error)) or _("Something went wrong.")
		frappe.log_error(title=f"Inventory count {name}")
		# Open again, so that a person can fix the product. What was posted stays posted.
		frappe.db.set_value(COUNT, name, {"status": "Counting", "error": message[:1000]})
		frappe.db.commit()  # nosemgrep
		frappe.clear_messages()
		return
	frappe.db.set_value(COUNT, name, {"status": "Completed", "completed_on": now_datetime(), "error": None})
	frappe.db.commit()  # nosemgrep


def post_next_owner(name):
	"""Hand the products of one other owner to the app that takes care of them. Returns None when there are no more."""
	doc = get_doc(name, "Updating Stock", lock=True)
	left = {"inventory_count": name, "posted": 0, "excluded": 0, "handler": ["is", "set"]}
	first = frappe.db.get_value(LINE, left, ["handler", "owner_name"], order_by="handler, owner_name", as_dict=True)
	if not first:
		return
	lines = frappe.get_all(
		LINE,
		filters={**left, "handler": first.handler, "owner_name": first.owner_name},
		fields=["name", "item_code", "item_name", "owner_name", "counted", "counted_qty", "expected_qty", "counted_at"],
		order_by="item_code",
		limit_page_length=0,
	)
	_set_new_quantities(doc, lines)
	module = next(handler for handler in get_handlers() if handler.__name__ == first.handler)
	with inactive_items_enabled(line.item_code for line in lines):
		result = module.post(doc, lines) or {}
	for line in lines:
		posted = result.get(line.item_code) or {}
		_mark_posted(line.name, posted.get("voucher_type"), posted.get("voucher_no"), posted.get("note"))
	return doc


def freeze_uncounted(doc):
	"""Products nobody counted: zero against the stock of this moment, and kept on the line as a record."""
	codes = frappe.get_all(
		LINE, filters={"inventory_count": doc.name, "counted": 0, "posted": 0}, pluck="item_code", limit_page_length=0
	)
	now = now_datetime()
	for code, (_actual, available) in get_available(codes, doc.warehouse).items():
		frappe.db.set_value(
			LINE, {"inventory_count": doc.name, "item_code": code},
			{"counted_qty": 0, "expected_qty": available, "counted_at": now}, update_modified=False,
		)  # fmt: skip


def mark_owners(doc):
	codes = frappe.get_all(LINE, filters={"inventory_count": doc.name, "posted": 0}, pluck="item_code", limit_page_length=0)
	frappe.db.set_value(
		LINE, {"inventory_count": doc.name, "posted": 0}, {"handler": None, "owner_name": None}, update_modified=False
	)
	for code, (handler, owner) in claim(codes).items():
		frappe.db.set_value(
			LINE, {"inventory_count": doc.name, "item_code": code}, {"handler": handler, "owner_name": owner}, update_modified=False
		)


def find_changed_since(doc, lines):
	"""Lines whose stock someone corrected with a Stock Reconciliation after they were counted."""
	latest = dict(
		frappe.db.sql(
			"""select item_code, max(creation) from `tabStock Ledger Entry`
			where voucher_type = 'Stock Reconciliation' and is_cancelled = 0 and warehouse = %s and item_code in %s
			group by item_code""",
			(doc.warehouse, [line.item_code for line in lines]),
		)
	)
	return [line for line in lines if latest.get(line.item_code) and latest[line.item_code] > line.counted_at]


def _set_new_quantities(doc, lines):
	"""Apply each difference to the stock of now. Sold after the count and not found in it: never below zero."""
	stock = get_available([line.item_code for line in lines], doc.warehouse, for_update=True)
	for line in lines:
		line.actual_qty, line.available_qty = stock[line.item_code]
		difference = flt(line.counted_qty) - flt(line.expected_qty)
		line.new_qty = max(flt(line.available_qty + difference, 6), 0)
		line.new_actual_qty = max(flt(line.actual_qty + difference, 6), 0)


@contextmanager
def inactive_items_enabled(item_codes):
	"""ERPNext refuses stock entries for a disabled Item. Nobody else sees the change: it isn't committed."""
	disabled = frappe.get_all("Item", filters={"name": ["in", list(item_codes)], "disabled": 1}, pluck="name", limit_page_length=0)
	try:
		for code in disabled:
			frappe.db.set_value("Item", code, "disabled", 0, update_modified=False)
		yield
	finally:
		for code in disabled:
			frappe.db.set_value("Item", code, "disabled", 1, update_modified=False)


def post_own_lines(doc, lines):
	changed = find_changed_since(doc, lines)
	if changed:
		frappe.throw(
			_("The stock of these products was corrected after they were counted. Count them again, or exclude them: {0}").format(
				", ".join(f"{line.item_name} ({line.item_code})" for line in changed[:10])
			)
		)
	_set_new_quantities(doc, lines)
	different = [line for line in lines if line.new_actual_qty != line.actual_qty]
	voucher = None
	if different:
		entry = frappe.new_doc("Stock Reconciliation")
		entry.purpose = "Stock Reconciliation"
		entry.company = doc.company
		for line in different:
			entry.append("items", {
				"item_code": line.item_code, "warehouse": doc.warehouse, "qty": line.new_actual_qty,
				# Only matters when ERPNext knows no cost for the product at all.
				"allow_zero_valuation_rate": 1,
			})  # fmt: skip
		entry.flags.ignore_permissions = True  # the role was checked when the count was completed
		with inactive_items_enabled(line.item_code for line in different):
			entry.insert()
			entry.submit()
		entry.add_comment("Comment", _("From the inventory count {0}").format(f"{doc.title} ({doc.name})"))
		voucher = entry.name
	for line in lines:
		_mark_posted(line.name, "Stock Reconciliation", voucher if line in different else None)


def _mark_posted(line, voucher_type=None, voucher_no=None, note=None):
	frappe.db.set_value(LINE, line, {
		"posted": 1, "error": note, "voucher_type": voucher_type if voucher_no else None, "voucher_no": voucher_no,
	}, update_modified=False)  # fmt: skip
