import frappe

from retail_store.webshop.checkout import checkout_context

no_cache = 1


def get_context(context):
	context.no_cache = 1
	context.title = "Checkout"
	context.body_class = "product-page"
	context.update(checkout_context())
	return context
