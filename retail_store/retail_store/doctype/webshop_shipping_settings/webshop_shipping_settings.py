import re

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import flt


class WebshopShippingSettings(Document):
	def validate(self):
		from retail_store.webshop.shipping_setup import store_postal_code

		# Switching the origin store moves the origin postal code with it.
		before = self.get_doc_before_save()
		store_changed = bool(before and before.origin_store != self.origin_store)
		postal_unchanged = bool(before and (before.origin_postal_code or "") == (self.origin_postal_code or ""))
		if self.origin_store and (not self.origin_postal_code or (store_changed and postal_unchanged)):
			self.origin_postal_code = store_postal_code(self.origin_store)
		code = re.sub(r"\s+", "", self.origin_postal_code or "").upper()
		if code and not re.match(r"^[ABCEGHJ-NPRSTVXY]\d[ABCEGHJ-NPRSTV-Z]\d[ABCEGHJ-NPRSTV-Z]\d$", code):
			frappe.throw(_("Origin Postal Code: enter a valid Canadian postal code, like T2P 1J9."))
		if code:
			self.origin_postal_code = f"{code[:3]} {code[3:]}"
		for row in self.rates or []:
			if flt(row.distance_to_km) and flt(row.distance_to_km) < flt(row.distance_from_km):
				frappe.throw(_("Row {0}: Distance To must be at least Distance From.").format(row.idx))
			if flt(row.order_to) and flt(row.order_to) <= flt(row.order_from):
				frappe.throw(_("Row {0}: Order Subtotal To must be above Order Subtotal From.").format(row.idx))
			if flt(row.rate) < 0:
				frappe.throw(_("Row {0}: Shipping Price cannot be negative.").format(row.idx))
		if flt(self.handling_fee) < 0 or flt(self.outside_area_rate) < 0:
			frappe.throw(_("Handling Fee and Fallback Shipping Price cannot be negative."))
		for row in self.rates or []:
			if min(flt(row.distance_from_km), flt(row.distance_to_km), flt(row.order_from), flt(row.order_to), flt(row.free_over)) < 0:
				frappe.throw(_("Row {0}: distances and order amounts cannot be negative.").format(row.idx))
		if self.shipping_income_account:
			info = frappe.db.get_value("Account", self.shipping_income_account, ["is_group", "root_type"], as_dict=True)
			if info and info.is_group:
				frappe.throw(_("Shipping Income Account cannot be a group account."))
			if info and info.root_type != "Income":
				frappe.throw(_("Shipping Income Account must be an income account."))
