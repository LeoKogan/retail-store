import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import validate_email_address

from retail_store.staff_notifications import HOURLY, NIGHTLY, PRODUCT_HEALTH, parse_emails


class StaffNotificationType(Document):
	def validate(self):
		seen = set()
		for row in self.allowed_roles or []:
			if row.role in seen:
				frappe.throw(_("Role {0} is listed twice.").format(row.role))
			seen.add(row.role)
		raw = (self.also_send_to or "").replace(";", ",").replace("\n", ",").split(",")
		for address in raw:
			address = address.strip()
			if address:
				if "@" not in address:
					frappe.throw(_("{0} is not a valid email address.").format(address))
				validate_email_address(address, throw=True)
		self.also_send_to = ", ".join(parse_emails(self.also_send_to))

	def on_trash(self):
		if self.name in (HOURLY, NIGHTLY, PRODUCT_HEALTH):
			frappe.throw(_("This notification is used by a scheduled report. Remove its roles and mailboxes instead."))
