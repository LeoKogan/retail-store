"""Item.product_id rules (External POS ID link).

Item.product_id stores the product's ID in the External POS. While both systems run
in parallel, every product sync, stock update and sale import finds the ERPNext Item
through this ID. If a stored ID were changed, renamed or mistyped, those syncs would
silently update a different product, or create a duplicate, and sales and stock would
land on the wrong Item.

The field is read-only on the form (Custom Field.read_only). Scripts may fill a blank
value; that is how an Item created in ERPNext receives its ID after it is pushed to the
External POS. Once a non-blank value is stored, it is immutable.

set_only_once is not used, because it would also block filling a blank ID after the
first insert. Sync code writes the ID with frappe.db.set_value; doc.save() is rejected
here when it would change an ID that is already set.

Moved here from the temporary migration app temp_mig, so the guard stays after temp_mig
is uninstalled.
"""

from __future__ import annotations

import frappe


def validate_product_id_immutable(doc, method=None):
	"""Refuse changes to a product_id that is already set."""
	if doc.is_new():
		return
	if not frappe.get_meta("Item").has_field("product_id"):
		return
	new = (doc.get("product_id") or "").strip()
	old = (frappe.db.get_value("Item", doc.name, "product_id") or "").strip()
	if old and new != old:
		frappe.throw(
			frappe._("Item {0}: product_id is immutable once set (current {1}, attempted {2}).").format(
				doc.name, repr(old), repr(new)
			)
		)
