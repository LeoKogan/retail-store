import re

import frappe
from frappe import _
from frappe.model.document import Document

SAFE_LINK = re.compile(r"^(/(?!/)|#|https?://|mailto:|tel:)", re.IGNORECASE)
COLOR = re.compile(r"^#([0-9a-f]{3}|[0-9a-f]{6})$", re.IGNORECASE)


class ShopFront(Document):
	def validate(self):
		self.check_link(self.hero_button_link)
		self.check_link(self.announcement_button_link)
		for row in self.stores:
			self.check_link(row.directions_link)
			self.check_link(row.instagram_link)
		for field in ("page_color", "text_color", "bar_color", "header_color"):
			# These go into the style of every public page.
			if self.get(field) and not COLOR.match(self.get(field)):
				frappe.throw(_("{0} must be a colour such as #212427").format(_(self.meta.get_label(field))))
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
