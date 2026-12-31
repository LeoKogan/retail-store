import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils.nestedset import get_descendants_of


class RetailStoreSettings(Document):
	def validate(self):
		self.validate_till_cash()
		self.validate_store_credit()
		group = self.outlet_warehouse_group
		if not group or not self.has_value_changed("outlet_warehouse_group"):
			return

		if not frappe.db.get_value("Warehouse", group, "is_group"):
			frappe.throw(_("{0} is not a group warehouse.").format(frappe.bold(group)))

		self.warn_about_outlets_outside(group)

	def warn_about_outlets_outside(self, group):
		"""Nothing is moved automatically, so list the warehouses someone still has to move."""
		inside = set(get_descendants_of("Warehouse", group, ignore_permissions=True))
		linked = frappe.get_all(
			"Store Outlets", filters={"warehouse": ["is", "set"]}, pluck="warehouse", order_by="name"
		)
		outside = [warehouse for warehouse in linked if warehouse not in inside]
		if outside:
			frappe.msgprint(
				_("These outlet warehouses are not in {0} yet: {1}. To move them, change their Parent Warehouse.").format(
					frappe.bold(group), ", ".join(outside)
				),
				title=_("Warehouses outside the group"),
				indicator="orange",
			)

	def validate_store_credit(self):
		mode = self.store_credit_mode_of_payment
		if not mode or not self.has_value_changed("store_credit_mode_of_payment"):
			return

		old = self.get_doc_before_save()
		if (
			old
			and old.store_credit_mode_of_payment
			and frappe.db.exists("Store Credit Entry", {"docstatus": 1})
		):
			frappe.throw(_("Customers already have store credit, so its payment method can't be changed."))

		for account in frappe.get_all("Mode of Payment Account", filters={"parent": mode}, pluck="default_account"):
			if frappe.db.get_value("Account", account, "root_type") != "Liability":
				frappe.throw(
					_("{0} uses account {1}, which is not a liability account. Store credit is money you owe customers.").format(
						frappe.bold(mode), frappe.bold(account)
					)
				)

	def validate_till_cash(self):
		from retail_store.pos.till_cash import validate_contra_account

		seen = set()
		for row in self.get("default_till_cash_contra_accounts") or []:
			if row.company in seen:
				frappe.throw(_("Company {0} is listed more than once in Default till cash contra account.").format(row.company))
			seen.add(row.company)
			validate_contra_account(row.contra_account, row.company)
			if frappe.db.get_value("Account", row.contra_account, "disabled"):
				frappe.throw(_("Account {0} is disabled.").format(row.contra_account))
