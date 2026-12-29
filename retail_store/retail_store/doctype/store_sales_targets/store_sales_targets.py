import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import flt, getdate, today

from retail_store.goals import get_lights_on_goal


class StoreSalesTargets(Document):
	def validate(self):
		self.validate_one_per_day()
		self.set_goal()

	def validate_one_per_day(self):
		"""Two targets for a day would count its goal and its commission twice."""
		if not (self.is_new() or self.has_value_changed("sales_target_date") or self.has_value_changed("outlet_name")):
			return
		other = frappe.db.get_value(
			"Store Sales Targets",
			{"outlet_name": self.outlet_name, "sales_target_date": self.sales_target_date, "name": ["!=", self.name]},
		)
		if other:
			frappe.throw(_("{0} already has a target for this day: {1}.").format(self.outlet_name, other))

	def set_goal(self):
		"""The goal is the target for the day or Keeps the Lights On, whichever is higher."""
		# Imports, and records from before there were two amounts, only have the goal.
		before = self.get_doc_before_save()
		if not flt(self.base_target) and not flt(self.lights_on_target) and not (before and flt(before.base_target)):
			self.base_target = self.sales_target

		# A day that is over keeps the goal that people worked towards.
		if getdate(self.sales_target_date) >= getdate(today()):
			self.lights_on_target = get_lights_on_goal(
				frappe.get_doc("Store Outlets", self.outlet_name), self.sales_target_date
			)
		self.sales_target = max(flt(self.base_target), flt(self.lights_on_target))
		if not self.sales_target and self.is_new():
			# Without a goal, every sale of the day would earn commission.
			frappe.throw(_("Enter a target for the day."))
