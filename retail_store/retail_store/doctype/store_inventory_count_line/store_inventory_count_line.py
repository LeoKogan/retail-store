import frappe
from frappe.model.document import Document


class StoreInventoryCountLine(Document):
	"""One product in a count. Written by retail_store/inventory_count.py."""


def on_doctype_update():
	frappe.db.add_unique("Store Inventory Count Line", ["inventory_count", "item_code"], "count_item")
