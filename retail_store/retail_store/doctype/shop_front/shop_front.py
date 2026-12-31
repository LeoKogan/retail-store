import re

import frappe
from frappe import _
from frappe.model.document import Document

SAFE_LINK = re.compile(r"^(/(?!/)|#|https?://|mailto:|tel:)", re.IGNORECASE)
COLOR_FIELDS = ("page_color", "text_color", "bar_color", "bar_text_color", "header_color", "header_text_color")
COLOR = re.compile(r"^#([0-9a-f]{3}|[0-9a-f]{6})$", re.IGNORECASE)
# Names and addresses that can't end the CSS they are written into.
FONT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _-]*$")
FONT_FILE = re.compile(r"^/(files|assets)/[^\"'()<>\\\\]+\.(woff2?|ttf|otf)$", re.IGNORECASE)


class ShopFront(Document):
	def validate(self):
		self.check_link(self.hero_button_link)
		self.check_link(self.announcement_button_link)
		for row in self.stores:
			self.check_link(row.directions_link)
			self.check_link(row.instagram_link)
		# These go into the style of every public page.
		for field in COLOR_FIELDS:
			if self.get(field) and not COLOR.match(self.get(field)):
				frappe.throw(_("{0} must be a colour such as #336699").format(_(self.meta.get_label(field))))
		for field in ("heading_font", "body_font"):
			if self.get(field) and not FONT.match(self.get(field)):
				frappe.throw(_("{0} must be the name of one font").format(_(self.meta.get_label(field))))
			if self.get(f"{field}_file") and not self.get(field):
				frappe.throw(_("Enter a name for the font in {0}").format(_(self.meta.get_label(f"{field}_file"))))
			if self.get(f"{field}_file") and not FONT_FILE.match(self.get(f"{field}_file")):
				frappe.throw(
					_("{0} must be a public WOFF2, WOFF, TTF or OTF file").format(
						_(self.meta.get_label(f"{field}_file"))
					)
				)
		if "<" in (self.custom_css or ""):
			frappe.throw(_("Custom CSS can't contain HTML"))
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
