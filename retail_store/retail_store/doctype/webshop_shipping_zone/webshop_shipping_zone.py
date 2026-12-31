import frappe
from frappe import _
from frappe.model.document import Document

NAMES = {
	"AB": "Alberta", "BC": "British Columbia", "MB": "Manitoba", "NB": "New Brunswick",
	"NL": "Newfoundland and Labrador", "NS": "Nova Scotia", "NT": "Northwest Territories",
	"NU": "Nunavut", "ON": "Ontario", "PE": "Prince Edward Island", "QC": "Quebec",
	"SK": "Saskatchewan", "YT": "Yukon",
}


class WebshopShippingZone(Document):
	def validate(self):
		seen = set()
		for row in self.provinces or []:
			code = (row.province or "").strip().upper()
			if code not in NAMES:
				frappe.throw(_("Row {0}: choose a Canadian province or territory.").format(row.idx))
			if code in seen:
				frappe.throw(_("Row {0}: {1} is listed twice.").format(row.idx, NAMES[code]))
			seen.add(code)
			row.province = code
			row.province_name = NAMES[code]
		if not seen and not (self.countries or "").strip():
				frappe.throw(_("Add at least 1 province or territory to this zone."))
