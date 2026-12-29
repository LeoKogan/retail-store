"""Past sales copied from another system as Sales Invoices.

Two fields on Sales Invoice (Custom Fields in fixtures):

* external_id         the sale's ID in that system. No two sales that aren't
                      cancelled can share one, so running an import twice adds nothing twice.
* is_backfilled_sale  the sale is history. It earns no loyalty points and moves no
                      store credit, because today's balances already include it.
                      The consignment app skips it too.

The marker is stored on the invoice instead of being a flag of the import script,
because cancelling the sale later, or a customer returning it, has to know as well.
The two are separate so that a new sale can carry an ID and still count.
"""

import frappe
from frappe import _

ID_FIELD = "external_id"
MARKER = "is_backfilled_sale"


def is_backfilled(doc):
	return bool(doc.get(MARKER))


def validate_invoice(doc, method=None):
	"""doc_events hook, before the store credit one."""
	if doc.doctype != "Sales Invoice":
		return
	_check_rights(doc)
	_check_external_id(doc)

	if is_backfilled(doc):
		if doc.redeem_loyalty_points:
			frappe.throw(
				_("A backfilled sale can't redeem loyalty points, because that would lower today's points. Enter that part of the payment under a mode of payment."),
				title=_("Backfilled sale"),
			)
		doc.loyalty_program = None
		doc.dont_create_loyalty_points = 1
	elif doc.is_return and doc.return_against and frappe.db.get_value("Sales Invoice", doc.return_against, MARKER):
		# For a return, ERPNext awards the points of the original sale again, even if it never had any.
		doc.loyalty_program = None


def _check_rights(doc):
	"""Read-only fields can still be sent to the server. A cashier could mark a sale to spend store credit for free."""
	before = doc.get_doc_before_save()
	changed = [f for f in (ID_FIELD, MARKER) if (doc.get(f) or None) != ((before and before.get(f)) or None)]
	if changed and "System Manager" not in frappe.get_roles():
		frappe.throw(
			_("Only a System Manager can change {0}.").format(", ".join(_(doc.meta.get_label(f)) for f in changed)),
			frappe.PermissionError,
		)


def _check_external_id(doc):
	external_id = (doc.get(ID_FIELD) or "").strip()
	doc.set(ID_FIELD, external_id or None)
	if not external_id:
		return
	other = frappe.db.get_value(
		"Sales Invoice", {ID_FIELD: external_id, "name": ["!=", doc.name], "docstatus": ["<", 2]}
	)
	if other:
		frappe.throw(
			_("{0} already has the External ID {1}.").format(frappe.bold(other), frappe.bold(frappe.utils.escape_html(external_id))),
			frappe.DuplicateEntryError,
		)
