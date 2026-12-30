import frappe
from frappe import _
from frappe.model.document import Document


class StoreInventoryCount(Document):
	"""One count of a store's stock. Made and changed at /inventory-count (retail_store/inventory_count.py)."""

	def on_trash(self):
		if self.status not in ("Scheduled", "Counting", "Cancelled") or frappe.db.exists(
			"Store Inventory Count Line", {"inventory_count": self.name, "voucher_no": ["is", "set"]}
		):
			frappe.throw(_("This count already changed stock, so it can't be deleted."))
		for doctype in ("Store Inventory Count Line", "Store Inventory Count Entry"):
			frappe.db.delete(doctype, {"inventory_count": self.name})
