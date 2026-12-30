"""Make cash the default payment method on every register, and add it where it is missing."""

import frappe

from retail_store.pos.default_cash import get_shared_cash, get_store_cash, is_cash, pick


def execute():
	for name in frappe.get_all("POS Profile", pluck="name"):
		doc = frappe.get_doc("POS Profile", name)
		cash = [row for row in doc.payments if is_cash(row.mode_of_payment)]
		store_cash = get_store_cash(doc.warehouse, doc.company)
		if not cash:
			mode = store_cash or get_shared_cash(doc.company)
			if not mode:
				print(f"{name} has no cash: {doc.company} has no payment method of type Cash with an account.")
				continue
			row = doc.append("payments", {"mode_of_payment": mode})
			row.db_insert()
			cash = [row]
		chosen = pick(cash, store_cash)
		# Only these rows change. Saving the whole profile could fail on something unrelated.
		for row in doc.payments:
			if int(row.default or 0) != int(row is chosen):
				row.db_set("default", int(row is chosen), update_modified=False)
		doc.clear_cache()
