import re

import frappe
from frappe import _
from frappe.model.document import Document

SAFE_LINK = re.compile(r"^(/(?!/)|#|https?://|mailto:|tel:)", re.IGNORECASE)


class ShopFront(Document):
	def validate(self):
		self.check_link(self.hero_button_link)
		for row in self.categories:
			self.check_link(row.link)
		for row in self.sections:
			# The anchor is used as an id in the page, so keep it to what an address can hold.
			row.anchor = frappe.scrub(row.anchor or row.heading).replace("_", "-")

	def check_link(self, link):
		if link and not SAFE_LINK.match(link.strip()):
			frappe.throw(_("The link {0} must start with / or https://").format(frappe.bold(link)))

	def on_update(self):
		from frappe.website.utils import clear_website_cache

		clear_website_cache()
