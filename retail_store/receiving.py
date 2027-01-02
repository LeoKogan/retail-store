"""Receiving suppliers' deliveries at /receiving.

Staff choose the store and the supplier, or one of the supplier's open Purchase Orders, scan
what came out of the boxes and save it. A manager checks the quantities and costs and completes
the delivery, which adds the products to the store's stock.

A delivery is a standard Purchase Receipt: a draft until it is completed, submitted afterwards.
So ERPNext does the stock, the cost of the products, the accounts and the Purchase Order's
progress, and the supplier's bill can be made from it in the Desk.

Quantities on the page are always in the product's stock unit ("pieces"), also when it is ordered
in boxes. Every save builds the rows again from those pieces: first what the Purchase Order still
expects for this store, then a row without an order for anything extra.

Consigned products belong to their consignor and come in through a drop-off, so they are refused
here. So are products of other suppliers. The apps that own such products name them with the hook of the inventory counts
(retail_inventory_count_handlers, see inventory_count.py).
"""

import frappe
from frappe import _
from frappe.utils import cint, flt, getdate, nowdate

from retail_store.inventory_count import MAX_QTY, PAGE, _like, _read_qty, claim, find_exact
from retail_store.pos.catalog_suppliers import CONSIGNOR_GROUP
from retail_store.staff import can_count, has_any_role

RECEIPT = "Purchase Receipt"
ORDER = "Purchase Order"
# Purchase Orders that no longer wait for products.
ORDER_DONE = ("Closed", "Completed", "On Hold", "Delivered", "Cancelled")

# Sees and changes costs, completes, and cancels.
MANAGER_ROLES = {"System Manager", "Store Manager", "Sales Store Manager", "Stock Manager"}

MAX_LINES = 500


# ---------------------------------------------------------------------------
# Access
# ---------------------------------------------------------------------------


def can_manage():
	return frappe.session.user != "Guest" and has_any_role(MANAGER_ROLES)


def require_receiver():
	if not can_count():
		frappe.throw(_("Receiving stock is only available to store staff."), frappe.PermissionError)


def require_manager():
	if not can_manage():
		frappe.throw(_("Only store managers can do this."), frappe.PermissionError)


# ---------------------------------------------------------------------------
# Lists
# ---------------------------------------------------------------------------


def _stores():
	"""{warehouse: store}"""
	rows = frappe.get_all(
		"Store Outlets", filters={"warehouse": ["is", "set"]}, fields=["name", "warehouse"], order_by="name", limit_page_length=0
	)
	return {row.warehouse: row.name for row in rows}


@frappe.whitelist()
def get_boot():
	require_receiver()
	return {
		"can_manage": can_manage(),
		"stores": list(_stores().values()),
		"today": nowdate(),
		"labels": "retail_labels" in frappe.get_installed_apps(),
	}


@frappe.whitelist()
def list_orders(search=None, store=None, start=0):
	"""Submitted Purchase Orders with products that a store still expects."""
	require_receiver()
	stores = _stores()
	warehouses = [warehouse for warehouse, name in stores.items() if not store or name == store]
	if not warehouses:
		return {"rows": [], "more": False}
	condition, values = "", {"warehouses": warehouses, "done": ORDER_DONE, "limit": PAGE + 1, "start": cint(start)}
	if (search or "").strip():
		condition = "and (po.name like %(search)s or po.supplier_name like %(search)s)"
		values["search"] = _like(search.strip())
	rows = frappe.db.sql(
		f"""select po.name, po.supplier, po.supplier_name, po.transaction_date, po.schedule_date, line.warehouse,
			count(distinct line.item_code) as products,
			sum((line.qty - line.received_qty) * line.conversion_factor) as pieces
		from `tabPurchase Order` po join `tabPurchase Order Item` line on line.parent = po.name
		where po.docstatus = 1 and po.status not in %(done)s and line.warehouse in %(warehouses)s
			and line.received_qty < line.qty and line.delivered_by_supplier = 0 {condition}
		group by po.name, line.warehouse order by po.schedule_date, po.name, line.warehouse
		limit %(limit)s offset %(start)s""",
		values,
		as_dict=True,
	)
	for row in rows:
		row.store = stores[row.pop("warehouse")]
	return {"rows": rows[:PAGE], "more": len(rows) > PAGE}


@frappe.whitelist()
def list_deliveries(tab="draft", search=None, store=None, start=0):
	"""`draft`: saved on this page and not completed. `received`: every supplier delivery, also those made in the Desk."""
	require_receiver()
	conditions = {
		"draft": "pr.docstatus = 0 and ifnull(pr.retail_receiving_id, '') != ''",
		"received": "pr.docstatus = 1 and pr.is_return = 0",
	}
	if tab not in conditions:
		frappe.throw(_("Unknown list."))
	stores = _stores()
	warehouses = [warehouse for warehouse, name in stores.items() if not store or name == store]
	if not warehouses:
		return {"rows": [], "more": False}
	condition, values = conditions[tab], {"warehouses": warehouses, "limit": PAGE + 1, "start": cint(start)}
	if (search or "").strip():
		condition += """ and (pr.name like %(search)s or pr.supplier_name like %(search)s
			or pr.supplier_delivery_note like %(search)s or pr.retail_purchase_order like %(search)s)"""
		values["search"] = _like(search.strip())
	rows = frappe.db.sql(
		f"""select pr.name, pr.supplier_name, pr.posting_date, pr.supplier_delivery_note, pr.owner,
			line.warehouse, count(distinct line.item_code) as products, sum(line.stock_qty) as pieces
		from `tabPurchase Receipt` pr join `tabPurchase Receipt Item` line on line.parent = pr.name
		where {condition} and line.warehouse in %(warehouses)s
		group by pr.name, line.warehouse order by pr.posting_date desc, pr.creation desc
		limit %(limit)s offset %(start)s""",
		values,
		as_dict=True,
	)
	for row in rows:
		row.store = stores[row.pop("warehouse")]
		row.owner = frappe.utils.get_fullname(row.owner)
	return {"rows": rows[:PAGE], "more": len(rows) > PAGE}


# ---------------------------------------------------------------------------
# Suppliers and products
# ---------------------------------------------------------------------------


@frappe.whitelist()
def search_suppliers(text=None):
	require_receiver()
	text = (text or "").strip()
	rows = frappe.get_all(
		"Supplier",
		filters={"disabled": 0},
		or_filters=[["name", "like", _like(text)], ["supplier_name", "like", _like(text)]],
		fields=["name", "supplier_name", "supplier_group"],
		order_by="supplier_name",
		limit_page_length=40,
	)
	return [row for row in rows if row.supplier_group != CONSIGNOR_GROUP][:15]


@frappe.whitelist()
def find_products(text, supplier, store=None, order=None):
	"""{"exact", "pieces", "rows"}: this supplier's products. `exact` is set for a barcode, a SKU or the supplier's own number.

	A row with `unlinked` has no supplier at all. Only managers get those, to link them to the supplier.
	"""
	require_receiver()
	_check_supplier(supplier)
	text = (text or "").strip()
	item, pieces = find_exact(text)
	code = item.name if item else None
	if text and not code:
		codes = frappe.get_all(
			"Item Supplier",
			filters={"supplier": supplier, "supplier_part_no": text, "parenttype": "Item"},
			pluck="parent",
			distinct=True,
		)
		code = codes[0] if len(codes) == 1 else None
	if code:
		rows = _describe([code])
		_check_product(rows[0])
		unlinked = _check_links(rows, supplier, order)
		rows[0].unlinked = int(bool(unlinked))
	else:
		rows = _search_products(text, supplier)
	if can_manage():
		warehouse = _get_warehouse(store)[0] if store else None
		currency, conversion_rate = _get_currency(supplier, warehouse)
		costs = _default_costs([row.item_code for row in rows], warehouse)
		for row in rows:
			row.rate = _convert(costs.get(row.item_code), conversion_rate)
			row.currency = currency
	return {"exact": bool(code), "pieces": pieces, "rows": rows}


# The suppliers of a product: on its Item, as a supplier or as the default supplier. A size or
# colour also has those of the product it is an option of.
LINKS = """(
	select row.parent as item_code, row.supplier from `tabItem Supplier` row where row.parenttype = 'Item'
	union
	select row.parent, row.default_supplier from `tabItem Default` row
	where row.parenttype = 'Item' and ifnull(row.default_supplier, '') != ''
)"""


def _search_products(text, supplier):
	if not text:
		return []
	own = f"(select link.item_code from {LINKS} link where link.supplier = %(supplier)s)"
	match = f"(item.name in {own} or item.variant_of in {own})"
	rows = _search(text, match, supplier)
	if rows or not can_manage():
		return rows
	linked = f"(select link.item_code from {LINKS} link)"
	rows = _search(text, f"item.name not in {linked} and ifnull(item.variant_of, '') not in {linked}", supplier)
	for row in rows:
		row.unlinked = 1
	return rows


def _search(text, condition, supplier):
	codes = frappe.db.sql_list(
		f"""select item.name from `tabItem` item
		where item.disabled = 0 and item.has_variants = 0 and item.is_stock_item = 1
			and (item.name like %(text)s or item.item_name like %(text)s) and {condition}
		order by item.item_name, item.name limit 20""",
		{"text": _like(text), "supplier": supplier},
	)
	return [row for row in _describe(codes) if not _refusal(row)]


def _get_suppliers(item_codes):
	"""{item_code: {supplier: name}}. Products without a supplier are left out."""
	if not item_codes:
		return {}
	# {the product or the product it is an option of: the products}
	members = {}
	for code, template in frappe.db.sql("select name, variant_of from `tabItem` where name in %s", (list(item_codes),)):
		members.setdefault(code, []).append(code)
		if template:
			members.setdefault(template, []).append(code)
	if not members:
		return {}
	found = {}
	for parent, supplier, name in frappe.db.sql(
		f"""select link.item_code, link.supplier, ifnull(supplier.supplier_name, link.supplier)
		from {LINKS} link left join `tabSupplier` supplier on supplier.name = link.supplier
		where link.item_code in %s""",
		(list(members),),
	):
		for code in members[parent]:
			found.setdefault(code, {})[supplier] = name
	return found


def _check_links(products, supplier, order=None):
	"""Refuse products of other suppliers. Returns the products without any supplier, for a manager to link.

	What the supplier's own Purchase Order has is always accepted.
	"""
	products = {row.item_code: row for row in products}
	ordered = set()
	if order and frappe.db.get_value(ORDER, order, "supplier") == supplier:
		ordered.update(frappe.get_all("Purchase Order Item", {"parent": order}, pluck="item_code", limit_page_length=0))
	suppliers = _get_suppliers(products)
	name = frappe.db.get_value("Supplier", supplier, "supplier_name") or supplier
	unlinked = []
	for code, row in products.items():
		if code in ordered or supplier in suppliers.get(code, {}):
			continue
		if code in suppliers:
			frappe.throw(
				_("{0} is a product of {1}, not of {2}. If {2} supplies it too, add that supplier to the product in the catalog first.").format(
					row.item_name, ", ".join(sorted(suppliers[code].values())), name
				)
			)
		if not can_manage():
			frappe.throw(_("{0} has no supplier yet. Ask a manager to link it to {1}.").format(row.item_name, name))
		unlinked.append(row)
	return unlinked


@frappe.whitelist(methods=["POST"])
def link_products(supplier, item_codes):
	"""Make a supplier the supplier of products that don't have one yet."""
	require_manager()
	_check_supplier(supplier)
	item_codes = list(dict.fromkeys(str(code) for code in frappe.parse_json(item_codes) or []))[:MAX_LINES]
	for row in _check_links(_describe(item_codes), supplier):
		_check_product(row)
		item = frappe.get_doc("Item", row.item_code)
		item.append("supplier_items", {"supplier": supplier})
		item.flags.ignore_permissions = True  # store managers may not change Items in the Desk
		item.save()


def _describe(item_codes):
	"""The products in the given order, as the page shows them."""
	if not item_codes:
		return []
	found = {
		row.item_code: row
		for row in frappe.get_all(
			"Item",
			filters={"name": ["in", list(item_codes)]},
			fields=[
				"name as item_code", "item_name", "image", "stock_uom", "is_stock_item", "is_purchase_item",
				"has_variants", "has_batch_no", "has_serial_no", "disabled",
			],
			limit_page_length=0,
		)
	}  # fmt: skip
	owners = claim(found)
	for code, row in found.items():
		row.consigned = int(code in owners)
		if not (row.image or "").startswith(("/files/", "/assets/", "https://")):
			row.image = None
	return [found[code] for code in item_codes if code in found]


def _refusal(item):
	"""Why a product can't be received here, or None."""
	if item.has_variants:
		return _("{0} has options, such as sizes. Receive each option.").format(item.item_name)
	if item.consigned:
		return _("{0} belongs to a consignor. Receive it with a consignor drop-off.").format(item.item_name)
	if item.disabled:
		return _("{0} is inactive. Make it active in the catalog first.").format(item.item_name)
	if not item.is_stock_item:
		return _("{0} doesn't keep stock.").format(item.item_name)
	if not item.is_purchase_item:
		return _("{0} is not set up to be bought. Allow purchase on its Item first.").format(item.item_name)
	if item.has_batch_no or item.has_serial_no:
		return _("{0} has batch or serial numbers. Receive it in the Desk with a Purchase Receipt.").format(item.item_name)


def _check_product(item):
	refusal = _refusal(item)
	if refusal:
		frappe.throw(refusal)


def _default_costs(item_codes, warehouse=None):
	"""{item_code: the last known cost of one piece, in the company's currency}. Products without one are left out."""
	if not item_codes:
		return {}
	rows = frappe.db.sql(
		"""select item.name, coalesce(nullif(item.last_purchase_rate, 0), nullif(bin.valuation_rate, 0), nullif(item.valuation_rate, 0)) as cost
		from `tabItem` item left join `tabBin` bin on bin.item_code = item.name and bin.warehouse = %s
		where item.name in %s""",
		(warehouse, list(item_codes)),
	)
	return {code: flt(cost) for code, cost in rows if cost}


def _get_currency(supplier, warehouse):
	"""(the supplier's currency, its rate in the company's currency or None when ERPNext knows none)"""
	from erpnext.setup.utils import get_exchange_rate

	company = frappe.db.get_value("Warehouse", warehouse, "company") if warehouse else frappe.db.get_default("company")
	own = frappe.get_cached_value("Company", company, "default_currency")
	currency = (frappe.db.get_value("Supplier", supplier, "default_currency") if supplier else None) or own
	if currency == own:
		return currency, 1
	return currency, flt(get_exchange_rate(currency, own, nowdate(), "for_buying")) or None


def _convert(cost, conversion_rate):
	return flt(cost / conversion_rate, 4) if cost and conversion_rate else None


# ---------------------------------------------------------------------------
# One delivery
# ---------------------------------------------------------------------------


def _get_warehouse(store):
	"""(warehouse, company) of a store"""
	warehouse = frappe.db.get_value("Store Outlets", store, "warehouse") if store else None
	if not store or not frappe.db.exists("Store Outlets", store):
		frappe.throw(_("Choose the store."))
	if not warehouse:
		frappe.throw(_("{0} has no warehouse yet. Set it on the store first.").format(store))
	return warehouse, frappe.db.get_value("Warehouse", warehouse, "company")


def _check_supplier(supplier):
	row = frappe.db.get_value("Supplier", supplier, ["disabled", "supplier_group"], as_dict=True) if supplier else None
	if not row:
		frappe.throw(_("Choose the supplier."))
	if row.supplier_group == CONSIGNOR_GROUP:
		frappe.throw(_("This supplier is a consignor. Receive their products with a consignor drop-off."))
	if row.disabled:
		frappe.throw(_("This supplier is disabled."))


def _get_order(name, company=None, lock=False):
	order = frappe.db.get_value(
		ORDER, name, ["name", "supplier", "supplier_name", "company", "docstatus", "status", "currency"],
		as_dict=True, for_update=lock,
	)  # fmt: skip
	if not order:
		frappe.throw(_("Purchase Order {0} doesn't exist.").format(name))
	if order.docstatus != 1 or order.status in ORDER_DONE:
		frappe.throw(_("Purchase Order {0} no longer waits for products.").format(name))
	if company and order.company != company:
		frappe.throw(_("Purchase Order {0} belongs to another company than this store.").format(name))
	return order


def _order_lines(order, warehouse):
	"""What a store still expects of a Purchase Order, in the order's own sequence and units."""
	return frappe.db.sql(
		"""select name, item_code, item_name, uom, conversion_factor, rate, qty - received_qty as waiting
		from `tabPurchase Order Item`
		where parent = %s and warehouse = %s and received_qty < qty and delivered_by_supplier = 0 order by idx""",
		(order, warehouse),
		as_dict=True,
	)


def _expected(order, warehouse):
	"""{item_code: {"ordered" pieces, "rate" for one piece}}, and how many products have to be received in the Desk."""
	lines = _order_lines(order, warehouse)
	products = {row.item_code: row for row in _describe(list(dict.fromkeys(line.item_code for line in lines)))}
	expected, left_out = {}, set()
	for line in lines:
		product = products.get(line.item_code)
		if not product or _refusal(product):
			left_out.add(line.item_code)
			continue
		row = expected.setdefault(line.item_code, {"ordered": 0, "rate": flt(line.rate) / flt(line.conversion_factor or 1)})
		row["ordered"] = flt(row["ordered"] + flt(line.waiting) * flt(line.conversion_factor), 6)
	return expected, len(left_out)


@frappe.whitelist()
def start_order(order, store):
	"""A new delivery with the products that a Purchase Order still expects. Nothing is saved yet."""
	require_receiver()
	warehouse, company = _get_warehouse(store)
	order = _get_order(order, company)
	expected, left_out = _expected(order.name, warehouse)
	if not expected and not left_out:
		frappe.throw(_("{0} doesn't wait for products of this order.").format(store))
	return _answer(
		store=store, supplier=order.supplier, supplier_name=order.supplier_name, order=order.name,
		currency=order.currency, expected=expected, left_out=left_out, counted={},
		drafts=frappe.get_all(
			RECEIPT, filters={"docstatus": 0, "retail_purchase_order": order.name, "set_warehouse": warehouse}, pluck="name"
		),
	)  # fmt: skip


def _answer(expected, counted, **values):
	"""The delivery for the page. Staff who aren't managers don't get costs."""
	lines = []
	for row in _describe(list(dict.fromkeys([*expected, *counted]))):
		code = row.item_code
		line = {
			"item_code": code,
			"item_name": row.item_name,
			"image": row.image,
			"stock_uom": row.stock_uom,
			"ordered": expected.get(code, {}).get("ordered", 0),
			"qty": counted.get(code, {}).get("qty", 0),
		}
		if can_manage():
			line["rate"] = counted[code]["rate"] if code in counted else flt(expected[code]["rate"], 4)
		lines.append(line)
	if not can_manage():
		values.pop("currency", None)
	return {**values, "lines": lines}


def _get_receipt(name, lock=False):
	if lock:
		frappe.db.get_value(RECEIPT, name, "name", for_update=True)
	if not frappe.db.exists(RECEIPT, name):
		frappe.throw(_("This delivery doesn't exist any more."), frappe.DoesNotExistError)
	doc = frappe.get_doc(RECEIPT, name)
	warehouse = doc.set_warehouse or (doc.items[0].warehouse if doc.items else None)
	store = _stores().get(warehouse)
	if not store or doc.is_return:
		frappe.throw(_("This Purchase Receipt is not a delivery to one of the stores."))
	return doc, store, warehouse


@frappe.whitelist()
def get_delivery(name):
	require_receiver()
	doc, store, warehouse = _get_receipt(name)
	counted = {}
	for row in doc.items:
		line = counted.setdefault(row.item_code, {"qty": 0, "amount": 0, "unknown": False})
		line["qty"] = flt(line["qty"] + flt(row.stock_qty), 6)
		line["amount"] += flt(row.rate) * flt(row.qty)
		line["unknown"] = line["unknown"] or (not flt(row.rate) and not row.allow_zero_valuation_rate)
	for line in counted.values():
		line["rate"] = None if line["unknown"] or not line["qty"] else flt(line["amount"] / line["qty"], 4)
	expected, left_out = {}, 0
	# A completed delivery shows what came, not what the order waits for now.
	if doc.docstatus == 0 and doc.retail_purchase_order:
		expected, left_out = _expected(doc.retail_purchase_order, warehouse)
	manager = can_manage()
	return _answer(
		name=doc.name, modified=str(doc.modified), docstatus=doc.docstatus, editable=bool(doc.docstatus == 0 and doc.retail_receiving_id),
		store=store, supplier=doc.supplier, supplier_name=doc.supplier_name, order=doc.retail_purchase_order or None,
		note=doc.supplier_delivery_note, posting_date=str(doc.posting_date), saved_by=frappe.utils.get_fullname(doc.owner),
		currency=doc.currency, left_out=left_out, expected=expected, counted=counted, drafts=[],
		can_discard=bool(doc.docstatus == 0 and doc.retail_receiving_id and (manager or doc.owner == frappe.session.user)),
		can_cancel=bool(doc.docstatus == 1 and manager),
		show_desk=bool(frappe.has_permission(RECEIPT, "read", doc=doc)),
	)  # fmt: skip


def _read_lines(lines):
	"""{item_code: {"item_code", "qty", "rate"}} of the lines with a quantity. `rate` is None when the cost isn't known."""
	lines = frappe.parse_json(lines) or []
	if len(lines) > MAX_LINES:
		frappe.throw(_("A delivery can have up to {0} products. Save the rest as a second delivery.").format(MAX_LINES))
	clean = {}
	for line in lines:
		code = str(line.get("item_code") or "")
		qty = flt(_read_qty(line.get("qty") or 0), 6)
		rate = line.get("rate")
		rate = None if rate in (None, "") else flt(_read_qty(rate), 6)
		if qty < 0 or flt(rate) < 0:
			frappe.throw(_("Quantities and costs can't be below zero."))
		if qty > MAX_QTY:
			frappe.throw(_("{0} is too many pieces. Was a barcode scanned as the quantity?").format(f"{qty:g}"))
		if code in clean:
			frappe.throw(_("{0} is in the delivery twice.").format(code))
		if qty:
			clean[code] = frappe._dict(qty=qty, rate=rate)
	products = {row.item_code: row for row in _describe(clean)}
	for code, line in clean.items():
		if code not in products:
			frappe.throw(_("Product {0} doesn't exist.").format(code))
		_check_product(products[code])
		if line.qty != int(line.qty) and frappe.db.get_value("UOM", products[code].stock_uom, "must_be_whole_number", cache=True):
			frappe.throw(_("{0} is received in whole numbers.").format(products[code].item_name))
		line.update(item_code=code, item_name=products[code].item_name, stock_uom=products[code].stock_uom)
	return clean


@frappe.whitelist(methods=["POST"])
def save_delivery(store, supplier, lines, receiving_id, name=None, modified=None, order=None, note=None, complete=0, same_note=0):
	"""Save a delivery as a draft, and with `complete` add it to the store's stock.

	`receiving_id` is made by the page, once for each new delivery: a save that is sent again, because
	its answer got lost, finds the delivery it already made. `modified` is the version the page loaded.
	Returns {"unlinked"} or {"same_note"}, and saves nothing, when the person has to decide something first.
	"""
	require_receiver()
	if cint(complete):
		require_manager()
	receiving_id = str(receiving_id or "").strip()
	if not name and (not receiving_id or len(receiving_id) > 100):
		frappe.throw(_("The page is out of date. Load it again."))
	warehouse, company = _get_warehouse(store)
	_check_supplier(supplier)
	lines = _read_lines(lines)
	if not lines:
		frappe.throw(_("Scan at least one product first."))
	unlinked = _check_links(lines.values(), supplier, order)
	if unlinked:
		return {"unlinked": [{"item_code": row.item_code, "item_name": row.item_name} for row in unlinked]}

	if not name:
		name = frappe.db.get_value(RECEIPT, {"retail_receiving_id": receiving_id}, "name")
		if name and frappe.db.get_value(RECEIPT, name, "docstatus"):
			return get_delivery(name)
		modified = None
	if name:
		doc, saved_store, _warehouse = _get_receipt(name, lock=True)
		if doc.docstatus or not doc.retail_receiving_id:
			frappe.throw(_("This delivery can't be changed any more."))
		if modified and str(doc.modified) != str(modified):
			frappe.throw(_("Someone else changed this delivery. Load the page again to see it."))
		if (saved_store, doc.supplier, doc.retail_purchase_order or None) != (store, supplier, order or None):
			frappe.throw(_("The store, supplier and order of a saved delivery can't be changed. Discard it and start again."))
	else:
		doc = frappe.new_doc(RECEIPT)
		doc.retail_receiving_id = receiving_id

	note = (note or "").strip()[:140]
	if cint(complete) and note and not cint(same_note):
		twin = frappe.db.get_value(
			RECEIPT, {"supplier": supplier, "supplier_delivery_note": note, "docstatus": 1, "is_return": 0}, ["name", "posting_date"]
		)
		if twin:
			return {"same_note": {"name": twin[0], "posting_date": str(twin[1])}}

	if order and _get_order(order, company, lock=True).supplier != supplier:
		frappe.throw(_("Purchase Order {0} is for another supplier.").format(order))
	_fill(doc, lines, company, warehouse, supplier, order, note)
	# The role was checked above. Store roles have no rights on Purchase Receipts in the Desk.
	doc.flags.ignore_permissions = True
	if doc.is_new():
		doc.run_method("set_missing_values")  # the supplier's address, contact and taxes
	doc.save()
	if cint(complete):
		missing = [line.item_name for code, line in lines.items() if _is_unknown(doc, code)]
		if missing:
			frappe.clear_messages()  # ERPNext warns about the same rows in its own words
			frappe.throw(_("Enter the cost first, or 0 if it was free: {0}").format(", ".join(missing[:10])))
		doc.submit()
	return get_delivery(doc.name)


def _is_unknown(doc, item_code):
	return any(row.item_code == item_code and not flt(row.rate) and not row.allow_zero_valuation_rate for row in doc.items)


def _fill(doc, lines, company, warehouse, supplier, order, note):
	manager = can_manage()
	# A person who may not see costs can't change them either: theirs come from the saved delivery.
	saved = {row.item_code: (flt(row.rate) / flt(row.conversion_factor or 1), row.allow_zero_valuation_rate) for row in doc.items}
	order_rows, mapped = {}, None
	if order:
		mapped = _map_order(order, warehouse)
		for row in mapped.items:
			order_rows.setdefault(row.item_code, []).append(row)

	if doc.is_new():
		if mapped:
			values = mapped.as_dict(no_default_fields=True)
			for key in ("items", "name", "docstatus", "retail_receiving_id", "naming_series"):
				values.pop(key, None)
			doc.update(values)
			doc.retail_purchase_order = order
		doc.company = company
		doc.supplier = supplier
		doc.set_warehouse = warehouse
		if not mapped:
			doc.currency, doc.conversion_rate = _get_currency(supplier, warehouse)
			if not doc.conversion_rate:
				frappe.throw(_("ERPNext has no exchange rate for {0}. Add a Currency Exchange in the Desk first.").format(doc.currency))
	doc.supplier_delivery_note = note or None
	doc.set_posting_time = 0
	doc.posting_date = nowdate()
	doc.ignore_pricing_rule = 1

	costs = _default_costs(list(lines), warehouse)
	doc.set("items", [])
	for code, line in lines.items():
		left = line.qty
		rate, free = None, 0
		if manager:
			rate, free = line.rate, int(line.rate == 0)
		elif code in saved:
			rate, free = saved[code]
			rate = None if not rate and not free else rate
		for row in order_rows.get(code, []):
			if left <= 0:
				break
			factor = flt(row.conversion_factor) or 1
			pieces = min(left, flt(flt(row.qty) * factor, 6))
			own = flt(row.rate) / factor
			# The page shows the cost of one piece, rounded. Only a cost that someone changed replaces the order's.
			kept = rate is None or abs(rate - own) < 0.0001
			values = row.as_dict(no_default_fields=True)
			for key in ("name", "amount", "base_amount", "net_amount", "base_net_amount", "received_qty", "stock_qty", "received_stock_qty"):
				values.pop(key, None)
			values.update(
				qty=_to_order_units(pieces, factor, row, line), warehouse=warehouse,
				rate=row.rate if kept else flt(rate * factor, 6),
				allow_zero_valuation_rate=int(not row.rate) if kept else free,
			)  # fmt: skip
			if not kept:
				# Otherwise ERPNext works the cost out again from the order's list price.
				values.update(price_list_rate=0, discount_percentage=0, discount_amount=0, margin_rate_or_amount=0)
			doc.append("items", values)
			left = flt(left - pieces, 6)
			extra_rate, extra_free = (own, int(not own)) if rate is None else (rate, free)
		if left > 0:
			if code in order_rows:
				rate, free = extra_rate, extra_free
			elif rate is None and not manager:
				rate = _convert(costs.get(code), flt(doc.conversion_rate) or 1)
			doc.append("items", {
				"item_code": code, "item_name": line.item_name, "qty": left, "uom": line.stock_uom, "stock_uom": line.stock_uom,
				"conversion_factor": 1, "rate": flt(rate), "price_list_rate": 0, "warehouse": warehouse, "allow_zero_valuation_rate": free,
			})  # fmt: skip


def _to_order_units(pieces, factor, row, line):
	qty = flt(pieces / factor, 6)
	if abs(qty - round(qty)) > 0.00001 and frappe.db.get_value("UOM", row.uom, "must_be_whole_number", cache=True):
		frappe.throw(
			_("{0} is ordered per {1} of {2}. Enter a multiple of {2}, or receive it in the Desk.").format(line.item_name, row.uom, f"{factor:g}")
		)
	return qty


def _map_order(order, warehouse):
	"""An unsaved Purchase Receipt with what a store still expects of a Purchase Order.

	The same mapping as ERPNext's make_purchase_receipt, which asks for Desk rights on Purchase
	Orders. Store roles don't have those: the page checked their role instead.
	"""
	from frappe.model.mapper import get_mapped_doc

	waiting = {line.name: line.waiting for line in _order_lines(order, warehouse)}

	def set_waiting_qty(source, target, _parent):
		target.qty = waiting[source.name]

	return get_mapped_doc(
		ORDER,
		order,
		{
			ORDER: {"doctype": RECEIPT, "field_map": {"supplier_warehouse": "supplier_warehouse"}, "validation": {"docstatus": ["=", 1]}},
			"Purchase Order Item": {
				"doctype": "Purchase Receipt Item",
				"field_map": {
					"name": "purchase_order_item", "parent": "purchase_order", "bom": "bom",
					"material_request": "material_request", "material_request_item": "material_request_item",
					"sales_order": "sales_order", "sales_order_item": "sales_order_item",
				},
				"condition": lambda row: row.name in waiting,
				"postprocess": set_waiting_qty,
			},
			"Purchase Taxes and Charges": {"doctype": "Purchase Taxes and Charges", "reset_value": True},
		},
		ignore_permissions=True,
	)  # fmt: skip


@frappe.whitelist(methods=["POST"])
def discard_delivery(name):
	"""Delete a saved delivery that isn't completed. No stock changes."""
	require_receiver()
	doc, _store, _warehouse = _get_receipt(name, lock=True)
	if doc.docstatus or not doc.retail_receiving_id:
		frappe.throw(_("This delivery can't be discarded any more."))
	if doc.owner != frappe.session.user:
		require_manager()
	frappe.delete_doc(RECEIPT, name, ignore_permissions=True)


@frappe.whitelist(methods=["POST"])
def cancel_delivery(name):
	"""Take a completed delivery back out of the stock. ERPNext refuses it once it is billed."""
	require_manager()
	doc, _store, _warehouse = _get_receipt(name, lock=True)
	if doc.docstatus != 1:
		frappe.throw(_("Only a completed delivery can be cancelled."))
	doc.flags.ignore_permissions = True
	doc.cancel()
	return get_delivery(name)
