"""Cash is the default payment method on every register.

A store with its own cash method (Set Up Stores makes one, such as "Main Street Cash") uses that.
"""

import frappe


def set_cash_default(doc, method=None):
	"""doc_events hook: POS Profile.before_validate."""
	cash = [row for row in doc.payments if is_cash(row.mode_of_payment)]
	store_cash = get_store_cash(doc.warehouse, doc.company)
	if not cash:
		# Someone may take cash off a register on purpose, so this only adds it to a new one.
		mode = doc.is_new() and (store_cash or get_shared_cash(doc.company))
		if not mode:
			return
		cash = [doc.append("payments", {"mode_of_payment": mode})]
	chosen = pick(cash, store_cash)
	for row in doc.payments:
		row.default = int(row is chosen)


def pick(cash, store_cash):
	"""The store's own cash, then the cash that is the default already, then the first one."""
	return (
		next((row for row in cash if row.mode_of_payment == store_cash), None)
		or next((row for row in cash if row.default), None)
		or cash[0]
	)


def is_cash(mode):
	return bool(mode) and frappe.db.get_value("Mode of Payment", mode, "type") == "Cash"


def get_store_cash(warehouse, company):
	store = warehouse and frappe.db.get_value("Store Outlets", {"warehouse": warehouse})
	name = store and f"{store} Cash"
	return name if name and is_cash(name) and has_account(name, company) else None


def get_shared_cash(company):
	modes = frappe.get_all(
		"Mode of Payment", filters={"enabled": 1, "type": "Cash"}, pluck="name", order_by="creation"
	)
	stores = {f"{name} Cash" for name in frappe.get_all("Store Outlets", pluck="name")}
	return next((mode for mode in modes if mode not in stores and has_account(mode, company)), None)


def has_account(mode, company):
	return frappe.db.exists("Mode of Payment Account", {"parent": mode, "company": company})
