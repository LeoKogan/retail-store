"""Store credit: a balance any customer can hold and pay with at the till.

How it fits ERPNext
-------------------
* Store Credit Entry is the ledger. A customer's balance is the sum of their
  submitted entries, so there is no second number that can drift.
* At the till, store credit is an ordinary Mode of Payment (chosen in Retail
  Store Settings) whose account is a liability. ERPNext's own invoice posting
  then debits that liability when credit is spent and credits it when a return
  is refunded to store credit.
* Credit added or taken away outside a sale posts a Journal Entry between the
  liability and an offset account, so the liability always covers the balances.

Entries are never changed or cancelled. Undoing one adds an opposite entry.

Other apps call add_credit() and get_balance(), and can listen for new entries
with a doc_events on_submit hook on "Store Credit Entry".
"""

import frappe
from frappe import _
from frappe.query_builder.functions import Sum
from frappe.utils import flt, fmt_money

from retail_store.backfill import is_backfilled

ENTRY = "Store Credit Entry"
SETTINGS = "Retail Store Settings"


def get_mode_of_payment():
	return frappe.db.get_single_value(SETTINGS, "store_credit_mode_of_payment")


def get_credit_account(company):
	"""The liability account behind the store credit payment method."""
	mode = get_mode_of_payment()
	account = mode and frappe.db.get_value(
		"Mode of Payment Account", {"parent": mode, "company": company}, "default_account"
	)
	if not account:
		frappe.throw(
			_("Store credit is not set up for {0} yet. Open Retail Store Settings and choose Set Up Store Credit.").format(
				frappe.bold(company)
			),
			title=_("Store credit is not set up"),
		)
	return account


def default_company():
	return frappe.defaults.get_user_default("Company") or frappe.db.get_single_value(
		"Global Defaults", "default_company"
	)


def get_balance(customer, company=None, for_update=False):
	"""What the customer can spend. for_update reads the newest committed entries."""
	company = company or default_company()
	entry = frappe.qb.DocType(ENTRY)
	query = (
		frappe.qb.from_(entry)
		.select(Sum(entry.amount))
		.where((entry.customer == customer) & (entry.company == company) & (entry.docstatus == 1))
	)
	if for_update:
		query = query.for_update()
	return flt(query.run()[0][0], 2)


def lock_balance(customer, company):
	"""Balance, with other tills held back until this transaction ends."""
	frappe.db.get_value("Customer", customer, "name", for_update=True)
	return get_balance(customer, company, for_update=True)


def is_walk_in_customer(customer):
	"""The shared customer a POS Profile falls back on. Credit there would belong to nobody."""
	return bool(customer and frappe.db.exists("POS Profile", {"customer": customer}))


def money(amount, company):
	return fmt_money(amount, currency=frappe.get_cached_value("Company", company, "default_currency"))


def add_credit(
	customer,
	amount,
	reference_doctype=None,
	reference_name=None,
	remarks=None,
	company=None,
	offset_account=None,
):
	"""Add credit outside a sale, or take it back with a negative amount.

	Posts a Journal Entry against offset_account, or against the default account
	in Retail Store Settings. Throws if the balance would go below zero. For
	server code only: the caller decides who may do this. Returns the entry name.

	A document used as the reference stays linked to the entry, so before it can be
	cancelled it needs "Store Credit Entry" in its ignore_linked_doctypes.
	"""
	return _make_entry(
		customer=customer,
		company=company or default_company(),
		amount=amount,
		entry_type="Added" if flt(amount) > 0 else "Removed",
		reference_doctype=reference_doctype,
		reference_name=reference_name,
		remarks=remarks,
		offset_account=offset_account,
	).name


def _make_entry(post_to_accounts=True, reversal=False, **values):
	doc = frappe.get_doc({"doctype": ENTRY, **values})
	doc.flags.made_by_system = True
	doc.flags.post_to_accounts = post_to_accounts
	doc.flags.reversal = reversal
	doc.flags.ignore_permissions = True
	# Credit is taken back while the document that gave it is being cancelled.
	doc.flags.ignore_links = flt(doc.amount) < 0 or reversal
	doc.insert()
	doc.submit()
	return doc


# Invoice hooks (doc_events for POS Invoice and Sales Invoice)


def _skip_invoice(doc):
	# Closing the till merges POS Invoices into consolidated Sales Invoices.
	# The POS Invoices already moved the credit, so counting those would double it.
	# Today's balances already include sales copied from another system.
	return bool(doc.get("is_consolidated")) or not doc.get("is_pos") or is_backfilled(doc)


def _credit_on_invoice(doc):
	mode = get_mode_of_payment()
	if not mode:
		return 0.0
	return flt(sum(flt(row.base_amount) for row in doc.payments if row.mode_of_payment == mode), 2)


def validate_invoice(doc, method=None):
	"""Refuse store credit the customer can't use, before the sale is submitted."""
	if _skip_invoice(doc):
		return
	used = _credit_on_invoice(doc)
	if not used:
		return

	if is_walk_in_customer(doc.customer):
		if doc.is_return:
			message = _(
				"This sale has no named customer, so it can't be refunded to store credit. Refund it another way, or ask a manager to add the credit to the customer's own record."
			)
		else:
			message = _("Choose the customer whose store credit is being used.")
		frappe.throw(message, title=_("Store credit needs a customer"))

	total = flt(doc.base_rounded_total) or flt(doc.base_grand_total)
	payable = flt(abs(total) - abs(flt(doc.get("loyalty_amount")) * flt(doc.conversion_rate or 1)), 2)
	if abs(used) > payable:
		# On a sale the difference would be handed out as cash change.
		frappe.throw(
			_("Store credit can't be more than the total of {0}.").format(frappe.bold(money(payable, doc.company))),
			title=_("Too much store credit"),
		)

	if not doc.is_return:
		_check_enough(doc.customer, doc.company, used, get_balance(doc.customer, doc.company))


def _check_enough(customer, company, wanted, balance):
	if flt(wanted, 2) > flt(balance, 2):
		name = frappe.db.get_value("Customer", customer, "customer_name") or customer
		frappe.throw(
			_("{0} has {1} in store credit, which is less than {2}.").format(
				frappe.bold(frappe.utils.escape_html(name)),
				frappe.bold(money(balance, company)),
				frappe.bold(money(wanted, company)),
			),
			title=_("Not enough store credit"),
		)


def on_submit_invoice(doc, method=None):
	if _skip_invoice(doc):
		return
	used = _credit_on_invoice(doc)
	if not used:
		return
	# Payments on a return are negative, so a refund adds credit.
	_make_entry(
		post_to_accounts=False,
		customer=doc.customer,
		company=doc.company,
		posting_date=doc.posting_date,
		amount=-used,
		entry_type="Return" if doc.is_return else "Sale",
		reference_doctype=doc.doctype,
		reference_name=doc.name,
	)


def on_cancel_invoice(doc, method=None):
	"""Put spent credit back, or take a refund back. The invoice reverses its own accounts."""
	if _skip_invoice(doc):
		return
	entries = frappe.get_all(
		ENTRY,
		filters={
			"reference_doctype": doc.doctype,
			"reference_name": doc.name,
			"entry_type": ["in", ["Sale", "Return"]],
			"docstatus": 1,
		},
		fields=["customer", "company", "amount"],
	)
	if not entries:
		return
	# The ledger keeps pointing at the cancelled invoice.
	doc.ignore_linked_doctypes = [*(doc.get("ignore_linked_doctypes") or []), ENTRY]
	amount = flt(sum(entry.amount for entry in entries), 2)
	if amount:
		_make_entry(
			post_to_accounts=False,
			reversal=True,
			customer=entries[0].customer,
			company=entries[0].company,
			amount=-amount,
			entry_type="Reversal",
			reference_doctype=doc.doctype,
			reference_name=doc.name,
			remarks=_("{0} {1} was cancelled").format(_(doc.doctype), doc.name),
		)


def validate_payment_entry(doc, method=None):
	"""A Payment Entry would move the liability account without touching the balance."""
	mode = get_mode_of_payment()
	if mode and doc.mode_of_payment == mode:
		frappe.throw(
			_("{0} can only be used on a till sale. To add or remove credit, open the customer and use the Store Credit menu.").format(
				frappe.bold(mode)
			),
			title=_("Not available here"),
		)


# Called from the browser


@frappe.whitelist()
def get_till_credit(customer: str, pos_profile: str) -> dict:
	"""What the till's payment screen needs to show for this customer."""
	from erpnext.selling.page.point_of_sale.point_of_sale import check_pos_profile_access

	if not pos_profile:
		frappe.throw(_("Choose a POS Profile."))
	check_pos_profile_access(pos_profile)
	mode = get_mode_of_payment()
	if not mode or not customer:
		return {"mode_of_payment": mode, "balance": 0, "walk_in": True}
	company = frappe.db.get_value("POS Profile", pos_profile, "company")
	return {
		"mode_of_payment": mode,
		"balance": get_balance(customer, company),
		"walk_in": is_walk_in_customer(customer),
	}


@frappe.whitelist()
def get_customer_credit(customer: str) -> list[dict]:
	"""Balance per company, for the Customer form. Empty until store credit is set up."""
	frappe.has_permission("Customer", "read", doc=customer, throw=True)
	frappe.has_permission(ENTRY, "read", throw=True)
	mode = get_mode_of_payment()
	if not mode:
		return []
	companies = frappe.get_all("Mode of Payment Account", filters={"parent": mode}, pluck="company")
	return [
		{
			"company": company,
			"balance": get_balance(customer, company),
			"currency": frappe.get_cached_value("Company", company, "default_currency"),
		}
		for company in companies
	]
