import frappe
from frappe.model.document import Document


class WebshopGuestCart(Document):
	"""A shopper's cart for the online shop, for guests and website users.

	The standard Webshop cart is a Quotation tied to a logged-in user. This
	DocType keeps the cart for guests too, keyed by a random token in a cookie.
	"""

	pass
