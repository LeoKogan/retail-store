import frappe
from frappe.model.document import Document


class StoreInventoryCountEntry(Document):
	"""One scan. The entries of a product add up to the counted quantity of its line."""


def on_doctype_update():
	frappe.db.add_index("Store Inventory Count Entry", ["inventory_count", "counted_by"], "count_user")
