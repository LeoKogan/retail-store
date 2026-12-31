import frappe

from retail_store.webshop.checkout import thanks_context

no_cache = 1


def get_context(context):
	context.no_cache = 1
	context.title = "Thank you"
	context.body_class = "product-page"
	order = frappe.form_dict.get("order")
	key = frappe.form_dict.get("key")
	data = thanks_context(order, key) if order and key else None
	if not data:
		raise frappe.DoesNotExistError
	context.update(data)
	return context
