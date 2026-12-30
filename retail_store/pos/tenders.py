"""What the web register can be paid with.

Cash, gift cards and store credit are checked by ERPNext and this app. Any other method,
such as a card, is money that a payment provider has to confirm first. The register has no
connection to one yet, so it refuses those instead of recording a payment that nobody took.
Helcim works on the desk till (Point of Sale).
"""

import frappe
from frappe import _
from frappe.utils import flt


def is_drawer_cash(mode_of_payment) -> bool:
	from retail_store.pos.cash import _is_drawer_cash

	return _is_drawer_cash(mode_of_payment, frappe.db.get_value("Mode of Payment", mode_of_payment, "type"))


def is_accepted(mode_of_payment) -> bool:
	from retail_store.pos.gift_cards import get_expired_mode, get_mode_of_payment
	from retail_store.pos.helcim import card_mode
	from retail_store.store_credit import get_mode_of_payment as get_store_credit_mode

	own = {get_mode_of_payment(), get_expired_mode(), get_store_credit_mode(), card_mode()} - {None, ""}
	return mode_of_payment in own or is_drawer_cash(mode_of_payment)


def check_payments(payments, cash_only=False, invoice=None) -> None:
	"""Runs on the server for every sale, so a changed page can't get around it."""
	from retail_store.pos.helcim import is_card_mode, verify_card_row

	for row in payments or []:
		mode, amount = row.get("mode_of_payment"), flt(row.get("amount"))
		if not mode or not amount:
			continue
		if amount < 0:
			frappe.throw(_("A payment can't be negative."))
		if is_card_mode(mode):
			if cash_only:
				frappe.throw(
					_("Only cash can be taken for a layaway or a sale on account."), title=_("Payment not taken")
				)
			verify_card_row(row, invoice)
			continue
		if not is_accepted(mode):
			frappe.throw(
				_(
					"{0} can't be used on the web register yet, because it can't confirm that the card was charged. Take another payment, or make this sale in Point of Sale."
				).format(frappe.bold(frappe.utils.escape_html(mode))),
				title=_("Payment not taken"),
			)
		if cash_only and not is_drawer_cash(mode):
			frappe.throw(
				_("Only cash can be taken for a layaway or a sale on account."), title=_("Payment not taken")
			)


def receive_cash(customer, company, amount, mode_of_payment, opening_entry, invoice=None):
	"""A Payment Entry for cash taken at the register, for an invoice or as an advance.

	Till roles have no rights on Payment Entry. The callers check that the person may use the
	register, and the amount against what is owed.
	"""
	from erpnext.accounts.party import get_party_account
	from erpnext.accounts.utils import get_account_currency

	check_payments([{"mode_of_payment": mode_of_payment, "amount": amount}], cash_only=True)
	account = frappe.db.get_value(
		"Mode of Payment Account", {"parent": mode_of_payment, "company": company}, "default_account"
	)
	if not account:
		frappe.throw(_("Set an account for {0} in Mode of Payment first.").format(mode_of_payment))
	receivable = get_party_account("Customer", customer, company)
	doc = frappe.get_doc(
		{
			"doctype": "Payment Entry",
			"payment_type": "Receive",
			"company": company,
			"mode_of_payment": mode_of_payment,
			"party_type": "Customer",
			"party": customer,
			"paid_from": receivable,
			"paid_to": account,
			# Given here, because ERPNext would look them up with the cashier's rights.
			"paid_from_account_currency": get_account_currency(receivable),
			"paid_from_account_type": "Receivable",
			"paid_to_account_currency": get_account_currency(account),
			"paid_to_account_type": frappe.get_cached_value("Account", account, "account_type"),
			"paid_amount": flt(amount, 2),
			"received_amount": flt(amount, 2),
			"source_exchange_rate": 1,
			"target_exchange_rate": 1,
			"retail_opening_entry": opening_entry,
			"references": [
				{
					"reference_doctype": "Sales Invoice",
					"reference_name": invoice,
					"allocated_amount": flt(amount, 2),
				}
			]
			if invoice
			else [],
		}
	)
	doc.flags.ignore_permissions = True
	doc.insert()
	doc.submit()
	return doc.name
