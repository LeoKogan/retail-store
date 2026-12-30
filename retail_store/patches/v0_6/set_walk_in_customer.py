"""Select the walk-in customer on registers that have no default customer."""

import frappe

from retail_store.pos.walk_in import get_or_create_walk_in_customer


def execute():
	registers = frappe.get_all("POS Profile", filters={"customer": ["is", "not set"]}, pluck="name")
	if not registers:
		return
	try:
		customer = get_or_create_walk_in_customer()
	except frappe.ValidationError as error:
		# Saving the POS Profile later sets it, or tells the person what is missing.
		print(f"No walk-in customer was set on the registers: {error}")
		return
	for name in registers:
		frappe.db.set_value("POS Profile", name, "customer", customer)
