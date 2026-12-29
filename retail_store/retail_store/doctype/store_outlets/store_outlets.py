import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils.nestedset import get_ancestors_of

from retail_store.goals import add_default_hours, prepare_lights_on_goals, update_goals


class StoreOutlets(Document):
	def validate(self):
		self.validate_warehouse()
		if self.is_new():
			add_default_hours(self)
		prepare_lights_on_goals(self)

	def on_update(self):
		update_goals(self)

	def validate_warehouse(self):
		"""An outlet's stock lives in one warehouse, and a warehouse serves one outlet."""
		if not self.warehouse or not self.has_value_changed("warehouse"):
			return

		if frappe.db.get_value("Warehouse", self.warehouse, "is_group"):
			frappe.throw(
				_("{0} is a group warehouse. Choose the warehouse that holds this outlet's stock.").format(
					frappe.bold(self.warehouse)
				)
			)

		group = frappe.db.get_single_value("Retail Store Settings", "outlet_warehouse_group")
		if group and group not in get_ancestors_of("Warehouse", self.warehouse):
			frappe.throw(
				_("Warehouse {0} is not in the outlet group {1}. Choose a warehouse from that group.").format(
					frappe.bold(self.warehouse), frappe.bold(group)
				)
			)

		other = frappe.db.get_value(
			"Store Outlets", {"warehouse": self.warehouse, "name": ["!=", self.name]}, "name"
		)
		if other:
			frappe.throw(
				_("Warehouse {0} already belongs to outlet {1}.").format(
					frappe.bold(self.warehouse), frappe.bold(other)
				)
			)


def warehouse_dashboard(data):
	"""Add the linked outlet to the Connections of the ERPNext Warehouse form."""
	data.setdefault("fieldname", "warehouse")
	data.setdefault("non_standard_fieldnames", {})["Store Outlets"] = "warehouse"
	data.setdefault("transactions", []).append({"label": _("Retail Store"), "items": ["Store Outlets"]})
	return data
