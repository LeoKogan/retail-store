import re

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import flt


class WebshopShippingSettings(Document):
	def validate(self):
		from retail_store.webshop.shipping import ORIGIN_POSTAL_CODES

		# Switching the origin store moves the origin postal code with it, unless staff typed a custom one.
		if self.origin_store and (not self.origin_postal_code or self.origin_postal_code in ORIGIN_POSTAL_CODES.values()):
			self.origin_postal_code = ORIGIN_POSTAL_CODES.get(self.origin_store, self.origin_postal_code)
		code = re.sub(r"\s+", "", self.origin_postal_code or "").upper()
		if code and not re.match(r"^[ABCEGHJ-NPRSTVXY]\d[ABCEGHJ-NPRSTV-Z]\d[ABCEGHJ-NPRSTV-Z]\d$", code):
			frappe.throw(_("Origin Postal Code: enter a valid Canadian postal code, like T3B 5X4."))
		if code:
			self.origin_postal_code = f"{code[:3]} {code[3:]}"
		for row in self.rates or []:
			if flt(row.distance_to_km) and flt(row.distance_to_km) < flt(row.distance_from_km):
				frappe.throw(_("Row {0}: Distance To must be at least Distance From.").format(row.idx))
			if flt(row.order_to) and flt(row.order_to) <= flt(row.order_from):
				frappe.throw(_("Row {0}: Order Subtotal To must be above Order Subtotal From.").format(row.idx))
			if flt(row.rate) < 0:
				frappe.throw(_("Row {0}: Shipping Price cannot be negative.").format(row.idx))
		if self.shipping_income_account:
			info = frappe.db.get_value("Account", self.shipping_income_account, ["is_group", "root_type"], as_dict=True)
			if info and info.is_group:
				frappe.throw(_("Shipping Income Account cannot be a group account."))
