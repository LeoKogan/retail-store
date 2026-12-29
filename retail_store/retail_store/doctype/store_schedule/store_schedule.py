import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import get_datetime, time_diff_in_hours

OPEN_SHIFT_COLOR = "#2ec936"
NO_OUTLET_COLOR = "#6c757d"


class StoreSchedule(Document):
	def validate(self):
		self.validate_times()
		self.set_display_fields()

	def validate_times(self):
		if not (self.time_in and self.time_out):
			return
		if get_datetime(self.time_out) <= get_datetime(self.time_in):
			frappe.throw(_("Time Out must be after Time In."))
		self.expected_work_hours = round(time_diff_in_hours(self.time_out, self.time_in), 2)

	def set_display_fields(self):
		"""Same result for shifts saved from the Manage Shifts page, the Desk form and scripts."""
		if not self.employee:
			self.prefered_name = None
			self.employee_email = None

		self.assigned = 1 if self.employee else 0
		who = (self.prefered_name or self.employee) if self.employee else _("Open Shift")
		self.calendar_text = f"{who.strip()} @ {self.outlet_name}"
		self.outlet_color = frappe.db.get_value("Store Outlets", self.outlet_name, "outlet_color")
		self.color = self.outlet_color or (NO_OUTLET_COLOR if self.employee else OPEN_SHIFT_COLOR)
