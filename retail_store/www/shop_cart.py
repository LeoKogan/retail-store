import frappe

from retail_store.webshop import cart as cart_api
from retail_store.webshop.checkout import loyalty_offer

no_cache = 1


def get_context(context):
	context.no_cache = 1
	context.title = "Cart"
	context.body_class = "product-page"
	cart = cart_api.get_cart()
	context.cart = cart_api.priced_cart(cart) if cart else cart_api.priced_cart(None)
	context.loyalty = loyalty_offer()
	context.logged_in = frappe.session.user != "Guest"
	from retail_store.webshop.portal import signup_disabled

	context.signup_disabled = signup_disabled()
	return context
