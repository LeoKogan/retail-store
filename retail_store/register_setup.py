"""Create each store's register (POS Profile) and accounts, as part of Set Up Stores (store_setup.py).

ERPNext links a payment method to one account per company. So that each store's cash stays
apart, every store gets its own cash payment method with its own account. Card payments are
paid out to the company as a whole and share an account. The store's cost center goes on
every sale, which gives sales and profit per store.
"""

import frappe
from frappe import _
from frappe.utils import cint

from retail_store.pos import walk_in
from retail_store.pos.pay_buttons import is_cheque

CARD = "Credit Card"


@frappe.whitelist()
def get_register_setup(company: str):
	"""What the setup window suggests for the company's registers, and what stops it from making them."""
	frappe.only_for("System Manager")
	stores = get_stores_without_register(company)
	problems = get_problems(company)
	payments, without_account = get_payment_methods(company)
	return {
		"problems": problems,
		"payments": payments,
		"without_account": without_account,
		"taxes_and_charges": frappe.db.get_value(
			"Sales Taxes and Charges Template", {"company": company, "is_default": 1, "disabled": 0}
		),
		"selling_price_list": get_price_list(company),
		"rounds_sales": rounds_sales(company),
		"stores": [row.name for row in stores if row.warehouse],
		"stores_without_warehouse": [row.name for row in stores if not row.warehouse],
	}


def get_problems(company):
	problems = []
	for doctype in ("POS Profile", "Mode of Payment", "Account", "Cost Center"):
		if not frappe.has_permission(doctype, "create"):
			problems.append(_("Your user needs the Accounts Manager role."))
			break
	details = frappe.db.get_value("Company", company, ["write_off_account", "cost_center"], as_dict=True)
	if not details.write_off_account:
		problems.append(_("Company {0} has no Write Off Account.").format(company))
	if not details.cost_center:
		problems.append(_("Company {0} has no Default Cost Center.").format(company))
	for account_type in ("Cash", "Bank"):
		if not get_parent_account(company, account_type):
			problems.append(_("Company {0} has no account group of type {1}.").format(company, _(account_type)))
	return problems


def get_parent_account(company, account_type):
	"""The group new accounts of this type go in: next to the company's default one, if it has one."""
	default = frappe.db.get_value("Company", company, f"default_{account_type.lower()}_account")
	return (default and frappe.db.get_value("Account", default, "parent_account")) or frappe.db.get_value(
		"Account", {"company": company, "account_type": account_type, "is_group": 1}, order_by="lft"
	)


def get_payment_methods(company):
	"""What to offer besides cash: methods with an account in this company, and those without one."""
	accounts = get_payment_accounts(company)
	modes = frappe.get_all(
		"Mode of Payment", filters={"enabled": 1, "type": ["!=", "Cash"]}, pluck="name", order_by="name"
	)
	modes = [mode for mode in modes if not is_cheque(mode)]
	offered = [{"mode_of_payment": mode, "account": accounts[mode]} for mode in modes if accounts.get(mode)]
	if not offered and CARD in modes:
		offered = [{"mode_of_payment": CARD, "account": None}]
	names = [row["mode_of_payment"] for row in offered]
	return offered, [mode for mode in modes if mode not in names]


def get_payment_accounts(company):
	rows = frappe.get_all(
		"Mode of Payment Account", filters={"company": company}, fields=["parent", "default_account"]
	)
	return {row.parent: row.default_account for row in rows}


def get_price_list(company):
	filters = {
		"selling": 1,
		"enabled": 1,
		"currency": frappe.db.get_value("Company", company, "default_currency"),
	}
	default = frappe.db.get_single_value("Selling Settings", "selling_price_list")
	if default and frappe.db.exists("Price List", {**filters, "name": default}):
		return default
	names = frappe.get_all("Price List", filters=filters, pluck="name")
	return names[0] if len(names) == 1 else None


def rounds_sales(company):
	"""ERPNext rounds to a whole amount for currencies without a smallest fraction, such as CAD."""
	if cint(frappe.db.get_single_value("Global Defaults", "disable_rounded_total")):
		return False
	currency = frappe.db.get_value("Company", company, "default_currency")
	return not frappe.db.get_value("Currency", currency, "smallest_currency_fraction_value")


def get_stores_without_register(company):
	"""Stores that aren't closed and whose warehouse has no active POS Profile."""
	taken = set(frappe.get_all("POS Profile", filters={"disabled": 0}, pluck="warehouse"))
	ours = set(frappe.get_all("Warehouse", filters={"company": company}, pluck="name"))
	return [
		row
		for row in frappe.get_all(
			"Store Outlets", filters={"status": ["!=", "Closed"]}, fields=["name", "warehouse"], order_by="name"
		)
		if not row.warehouse or (row.warehouse in ours and row.warehouse not in taken)
	]


class RegisterSetup:
	"""Makes the registers and what they need, reusing what is there.

	With `preview` on it writes nothing, and `new` and `kept` tell what it would do.
	"""

	def __init__(self, company, options, preview=False):
		problems = get_problems(company)
		if problems:
			frappe.throw(_("Registers can't be created yet.") + " " + " ".join(problems))
		self.company = company
		self.options = frappe._dict(options)
		self.preview = preview
		self.new = {"Account": [], "Cost Center": [], "Mode of Payment": [], "Customer": [], "POS Profile": []}
		self.kept = []
		self.defaults = frappe.db.get_value(
			"Company", company, ["abbr", "write_off_account", "cost_center", "default_currency"], as_dict=True
		)
		self.stops_rounding = bool(cint(self.options.stop_rounding) and rounds_sales(company))

	def run(self, stores):
		"""`stores` are rows with the store's name and warehouse."""
		waiting = []
		for store in stores:
			register = store.warehouse and frappe.db.get_value(
				"POS Profile", {"warehouse": store.warehouse, "disabled": 0}
			)
			if register:
				self.kept.append(register)
			else:
				waiting.append(store)
		if not waiting:
			self.stops_rounding = False
			return

		if self.stops_rounding and not self.preview:
			defaults = frappe.get_doc("Global Defaults")
			defaults.disable_rounded_total = 1
			defaults.save()
		shared = self.get_shared_payments()
		self.customer = walk_in.find_walk_in_customer()
		if not self.customer:
			self.customer = walk_in.NAME if self.preview else walk_in.get_or_create_walk_in_customer()
			self.new["Customer"].append(self.customer)
		for store in waiting:
			self.create_register(store, shared)

	def get_shared_payments(self):
		"""The payment methods every register takes."""
		rows = [frappe._dict(row) for row in self.options.payments or [] if row.get("mode_of_payment")]
		names = [row.mode_of_payment for row in rows]
		for name in names:
			if names.count(name) > 1:
				frappe.throw(_("Payment method {0} is in the list twice.").format(frappe.bold(name)))
		if not cint(self.options.separate_cash):
			cash = self.get_shared_cash()
			rows = [cash, *(row for row in rows if row.mode_of_payment != cash.mode_of_payment)]

		accounts = get_payment_accounts(self.company)
		for row in rows:
			current = accounts.get(row.mode_of_payment)
			if current and row.account and row.account != current:
				frappe.throw(
					_("Payment method {0} already uses account {1}. Change it in the Mode of Payment first.").format(
						frappe.bold(row.mode_of_payment), frappe.bold(current)
					)
				)
			row.account = current or row.account or self.ensure_account(row.mode_of_payment, "Bank")
			if not current:
				self.link_account(row.mode_of_payment, row.account)
		return rows

	def get_shared_cash(self):
		modes = frappe.get_all(
			"Mode of Payment", filters={"enabled": 1, "type": "Cash"}, pluck="name", order_by="creation"
		)
		accounts = get_payment_accounts(self.company)
		mode = next((name for name in modes if accounts.get(name)), modes[0] if modes else None)
		account = accounts.get(mode) or frappe.db.get_value("Company", self.company, "default_cash_account")
		if not mode or not account:
			frappe.throw(_("There is no payment method of type Cash with an account in {0}.").format(self.company))
		return frappe._dict(mode_of_payment=mode, account=account)

	def create_register(self, store, shared):
		payments, change_account = list(shared), None
		if cint(self.options.separate_cash):
			name = _("{0} Cash").format(store.name)
			current = get_payment_accounts(self.company).get(name)
			account = current or self.ensure_account(name, "Cash")
			if not frappe.db.exists("Mode of Payment", name):
				self.insert("Mode of Payment", name, {"mode_of_payment": name, "type": "Cash", "enabled": 1})
			if not current:
				self.link_account(name, account)
			payments.insert(0, frappe._dict(mode_of_payment=name, account=account))
		change_account = payments[0].account
		cost_center = self.ensure_cost_center(store.name)

		store_credit = frappe.db.get_single_value("Retail Store Settings", "store_credit_mode_of_payment")
		self.insert(
			"POS Profile",
			self.free_register_name(store.name),
			{
				"company": self.company,
				"warehouse": store.warehouse,
				"customer": self.customer,
				"currency": self.defaults.default_currency,
				"selling_price_list": self.options.selling_price_list or None,
				"taxes_and_charges": self.options.taxes_and_charges or None,
				"write_off_account": self.defaults.write_off_account,
				"write_off_cost_center": cost_center,
				"cost_center": cost_center,
				"account_for_change_amount": change_account,
				"update_stock": 1,
				"disable_rounded_total": cint(
					self.stops_rounding or frappe.db.get_single_value("Global Defaults", "disable_rounded_total")
				),
				# Barcode scanning needs the first. With the second on, choosing a card still records cash.
				"auto_add_item_to_cart": 1,
				"set_grand_total_to_default_mop": 0,
				"payments": [
					{
						"mode_of_payment": row.mode_of_payment,
						"default": cint(idx == 0),
						"allow_in_returns": cint(row.mode_of_payment == store_credit),
					}
					for idx, row in enumerate(payments)
				],
			},
		)

	def free_register_name(self, store_name):
		base = name = _("{0} Register").format(store_name)
		number = 1
		while frappe.db.exists("POS Profile", name):
			number += 1
			name = f"{base} {number}"
		return name

	def ensure_account(self, account_name, account_type):
		existing = frappe.db.get_value(
			"Account",
			{"company": self.company, "account_name": account_name},
			["name", "account_type", "is_group", "disabled"],
			as_dict=True,
		)
		if existing:
			if existing.is_group or existing.disabled or existing.account_type != account_type:
				frappe.throw(
					_("Account {0} already exists, but it isn't an active {1} account. Rename it, then try again.").format(
						frappe.bold(existing.name), _(account_type)
					)
				)
			return existing.name
		return self.insert(
			"Account",
			f"{account_name} - {self.defaults.abbr}",
			{
				"account_name": account_name,
				"account_type": account_type,
				"parent_account": get_parent_account(self.company, account_type),
				"company": self.company,
			},
		)

	def ensure_cost_center(self, store_name):
		existing = frappe.db.get_value(
			"Cost Center",
			{"company": self.company, "cost_center_name": store_name, "is_group": 0, "disabled": 0},
		)
		if existing:
			return existing
		return self.insert(
			"Cost Center",
			f"{store_name} - {self.defaults.abbr}",
			{
				"cost_center_name": store_name,
				"parent_cost_center": frappe.db.get_value(
					"Cost Center", self.defaults.cost_center, "parent_cost_center"
				),
				"company": self.company,
			},
		)

	def link_account(self, mode, account):
		if self.preview:
			return
		doc = frappe.get_doc("Mode of Payment", mode)
		doc.append("accounts", {"company": self.company, "default_account": account})
		doc.save()

	def insert(self, doctype, name, values):
		if not self.preview:
			doc = frappe.get_doc({"doctype": doctype, **values})
			doc.insert(set_name=name if doctype == "POS Profile" else None)
			name = doc.name
		self.new[doctype].append(name)
		return name
