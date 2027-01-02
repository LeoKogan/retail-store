"""Close a register with the sales of everyone who used it.

ERPNext's POS Closing Entry only takes sales made by the person who opened the register, and
refuses the others. Cashiers can share an open register here, so the closing takes every sale
on it. A register can only be open once at a time, so they all belong to the same opening.

ERPNext's own code still selects, adds up and checks the sales: it runs once per cashier.
"""

import frappe
from frappe.utils import flt, getdate

ERPNEXT = "erpnext.accounts.doctype.pos_closing_entry.pos_closing_entry"
TOTALS = ("grand_total", "net_total", "total_quantity", "total_taxes_and_charges")


def other_cashiers(pos_profile, user, start) -> list[str]:
	"""Who else has sales on this register that no closing has taken yet, since the opening day."""
	if frappe.db.get_single_value("POS Settings", "invoice_type") == "POS Invoice":
		return []  # the web register and our till write Sales Invoices
	owners = frappe.get_all(
		"Sales Invoice",
		filters={
			"docstatus": 1,
			"is_pos": 1,
			"is_created_using_pos": 1,
			"pos_profile": pos_profile,
			"pos_closing_entry": ["is", "not set"],
			"posting_date": [">=", getdate(start)],
			"owner": ["!=", user],
		},
		pluck="owner",
		distinct=True,
		order_by="owner asc",
	)
	return owners


def make_closing_entry(opening):
	"""ERPNext's closing entry for this opening, with every cashier's sales in it."""
	make = frappe.get_attr(f"{ERPNEXT}.make_closing_entry_from_opening")
	closing = make(opening)
	for user in other_cashiers(opening.pos_profile, opening.user, opening.period_start_date):
		part = make(
			frappe._dict(
				name=opening.name,
				period_start_date=opening.period_start_date,
				pos_profile=opening.pos_profile,
				company=opening.company,
				user=user,
			)
		)
		for row in part.sales_invoices:
			closing.append("sales_invoices", _values(row))
		_add_up(closing, "payment_reconciliation", part.payment_reconciliation, "mode_of_payment", "expected_amount")
		_add_up(closing, "taxes", part.taxes, "account_head", "amount")
		for field in TOTALS:
			closing.set(field, flt(closing.get(field)) + flt(part.get(field)))
		closing.period_end_date = part.period_end_date
	return closing


def _values(row) -> dict:
	return {
		field: row.get(field)
		for field in ("sales_invoice", "posting_date", "customer", "grand_total", "is_return", "return_against")
	}


def _add_up(closing, table, rows, key, amount):
	ours = {row.get(key): row for row in closing.get(table)}
	for row in rows:
		name = row.get(key)
		if name in ours:
			ours[name].set(amount, flt(ours[name].get(amount)) + flt(row.get(amount)))
		else:
			ours[name] = closing.append(table, {key: name, "opening_amount": 0, amount: row.get(amount)})


@frappe.whitelist()
def get_invoices(start, end, pos_profile, user):
	"""Replaces ERPNext's method of the same name, which fills the POS Closing Entry form."""
	read = frappe.get_attr(f"{ERPNEXT}.get_invoices")
	result = read(start, end, pos_profile, user)
	for other in other_cashiers(pos_profile, user, start):
		part = read(start, end, pos_profile, other)
		result["invoices"] = list(result["invoices"]) + list(part["invoices"])
		for table, key, amount in (("payments", "mode_of_payment", "amount"), ("taxes", "account_head", "tax_amount")):
			sums = {row[key]: row for row in result[table]}
			for row in part[table]:
				if row[key] in sums:
					sums[row[key]][amount] = flt(sums[row[key]][amount]) + flt(row[amount])
				else:
					sums[row[key]] = row
			result[table] = list(sums.values())
	return result


class SharedRegisterMixin:
	"""Added to POS Closing Entry (extend_doctype_class in hooks.py).

	ERPNext compares each sale's owner with the closing's user. Each cashier's sales are checked
	with that cashier as the user, so its other checks (register, submitted, not closed) still hold.
	"""

	def validate_sales_invoices(self):
		rows, user = self.sales_invoices, self.user
		owners = dict(
			frappe.get_all(
				"Sales Invoice",
				filters={"name": ["in", [row.sales_invoice for row in rows]]},
				fields=["name", "owner"],
				as_list=True,
			)
			if rows
			else []
		)
		try:
			for owner in dict.fromkeys(owners.get(row.sales_invoice) for row in rows):
				self.user = owner or user
				self.sales_invoices = [row for row in rows if owners.get(row.sales_invoice) == owner]
				super().validate_sales_invoices()
		finally:
			self.sales_invoices, self.user = rows, user

	def validate_session_invoices_are_included(self):
		"""Refuse a closing that misses a sale, whoever made it."""
		user = self.user
		try:
			for cashier in [user, *other_cashiers(self.pos_profile, user, self.period_start_date)]:
				self.user = cashier
				super().validate_session_invoices_are_included()
		finally:
			self.user = user
