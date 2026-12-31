import frappe
from frappe import _
from frappe.model.document import Document

from retail_store import staff_notifications as notifications


class StaffNotificationSubscription(Document):
	def validate(self):
		if not self.employee:
			self.employee = notifications.user_employee(self.user)
		if self.employee and frappe.db.get_value("Employee", self.employee, "user_id") != self.user:
			frappe.throw(_("The Employee is not linked to this User."))
		self.email = notifications.user_email(self.user)
		if not self.custom_mobile:
			self.mobile = (frappe.db.get_value("Employee", self.employee, "cell_number") or "") if self.employee else ""
		seen = set()
		for row in self.subscriptions or []:
			key = (row.notification, row.method)
			if key in seen:
				frappe.throw(_("{0} by {1} is listed twice.").format(row.notification, row.method))
			seen.add(key)
