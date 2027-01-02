import unittest
from unittest.mock import Mock, patch

try:
	import frappe
except ImportError as error:
	raise unittest.SkipTest("needs a bench") from error

from retail_store.tests import test_helcim_manual_cancel as manual


class TestHelcimFollowup(unittest.TestCase):
	def setUp(self):
		self.c = manual.TestManualCardCancellation("test_cashier_can_cancel_without_reader_checkbox")
		self.c.setUp()
		self.addCleanup(self.c.doCleanups)
		self.b = self.c.base
		self.h = self.b.h
		self.m = self.c.m
		from retail_store.pos import register
		self.r = register

		self.inv = self.b.inv
		self.inv.update(
			owner="cashier@example.com", pos_profile="Register", retail_web_register=1,
			retail_device_id="browser-1", retail_cart='{"items":[{"item_code":"ITEM","qty":1}]}',
			customer="Customer", customer_name="Customer", remarks=None,
			items=[frappe._dict(item_code="ITEM", item_name="Item", qty=1, rate=20)],
		)
		self.first = self.c.txn
		self.second = self.make_txn("T2", "Timed Out")
		self.transactions = {"T1": self.first, "T2": self.second}

		def get_doc(dt, name, **kw):
			if dt == "Helcim Transaction":
				return self.transactions[name]
			return self.inv
		self.b.put(patch.object(frappe, "get_doc", side_effect=get_doc, create=True))

		def get_all(dt, *args, **kw):
			filters = kw.get("filters") or {}
			if dt == "Comment":
				return list(self.c.comments)
			if dt == "Helcim Transaction":
				rows = list(reversed(list(self.transactions.values())))
				return [t for t in rows if t.invoice == "S1" and (
					not isinstance(filters, dict) or "invoice" not in filters or filters["invoice"] in ("S1", ["in", ["S1"]])
				) and self.matches_status(t, filters)]
			if dt == "Sales Invoice":
				return [self.inv] if self.inv.docstatus == 0 else []
			return []
		frappe.get_all.side_effect = get_all

		self.b.api.recheck_transaction.side_effect = self.recheck
		self.b.api.start_purchase.side_effect = self.start
		frappe.db.set_value.side_effect = self.set_value
		frappe.db.get_value.side_effect = lambda dt, name, field=None, **kw: (
			self.transactions[name].get(field) if dt == "Helcim Transaction" and isinstance(field, str)
			else name
		)
		self.b.put(patch.object(self.r, "_get_draft", side_effect=self.real_get_draft()))
		self.b.put(patch.object(self.r, "require_till"))
		self.b.put(patch.object(self.r, "check_profile"))
		self.b.put(patch("retail_store.pos.access.check_profile"))
		self.b.put(patch.object(frappe, "format_value", side_effect=lambda value, *a, **kw: str(value), create=True))
		self.b.put(patch.object(self.r, "_publish_display"))
		self.b.put(patch.object(self.r, "_opening_name", return_value="OPEN-1"))
		self.delete = self.b.put(patch.object(frappe, "delete_doc", create=True))

	def real_get_draft(self):
		# The base fixture patches _get_draft; restore the original below by calling
		# the function object saved at import time.
		return ORIGINAL_GET_DRAFT

	def matches_status(self, txn, filters):
		if not isinstance(filters, dict) or "status" not in filters:
			return True
		status = filters["status"]
		return txn.status in status[1] if isinstance(status, list) else txn.status == status

	def make_txn(self, name, status):
		t = frappe._dict(
			name=name, status=status, transaction_type="Purchase", amount=20,
			transaction_id=None, invoice="S1", invoice_doctype="Sales Invoice",
			invoice_number="S1-" + name, error_message="",
		)
		t.save = Mock()
		t.add_comment = Mock()
		return t

	def recheck(self, name):
		t = self.transactions[name]
		return {"transaction": name, "status": t.status, "invoice": t.invoice, "invoice_doctype": "Sales Invoice"}

	def start(self, invoice, amount, **kw):
		self.transactions["T3"] = self.make_txn("T3", "Pending")
		return {"status": "Pending", "transaction": "T3"}

	def set_value(self, dt, name, field, value=None, **kw):
		obj = self.transactions[name] if dt == "Helcim Transaction" else self.inv
		obj.update(field if isinstance(field, dict) else {field: value})

	def test_cancel_closes_every_open_attempt_and_allows_cash(self):
		self.first.status = "Timed Out"
		self.second.status = "Pending"
		other = self.make_txn("OTHER", "Timed Out")
		other.invoice = "S2"
		self.transactions["OTHER"] = other

		result = self.m.mark_card_payment_cancelled("T2")

		self.assertEqual(result["status"], "Cancelled")
		self.assertEqual([self.first.status, self.second.status], ["Cancelled", "Cancelled"])
		self.assertEqual(other.status, "Timed Out")
		self.b.api.recheck_transaction.assert_any_call("T1")
		self.b.api.recheck_transaction.assert_any_call("T2")
		self.h.assert_no_open_card_attempts("S1", [frappe._dict(mode_of_payment="Cash", amount=20)])

	def test_resend_supersedes_previous_attempt_and_cash_then_works(self):
		del self.transactions["T2"]
		result = self.h.resend_card_payment("T1", cart={"name": "S1", "pos_profile": "Register"}, amount=20)
		self.assertEqual(result["transaction"], "T3")
		self.assertEqual(self.first.status, "Cancelled")
		self.assertIn("superseded by T3", self.first.error_message)
		self.m.mark_card_payment_cancelled("T3")
		self.h.assert_no_open_card_attempts("S1", [])

	def test_cancel_records_approval_of_an_earlier_attempt(self):
		def recheck(name):
			if name == "T1":
				self.first.status = "Approved"
			return self.recheck(name)
		self.b.api.recheck_transaction.side_effect = recheck
		result = self.m.mark_card_payment_cancelled("T2")
		self.assertEqual(result["status"], "Approved")
		self.assertEqual(len(self.inv.payments), 1)
		self.assertEqual(self.second.status, "Timed Out")

	def test_cancel_with_unreachable_earlier_attempt_closes_nothing(self):
		def client_list(**kw):
			if kw.get("invoice_number") == self.first.invoice_number:
				raise manual.MockHelcimError("offline")
			return frappe._dict(data=[])
		self.c.client.list_card_transactions.side_effect = client_list
		with self.assertRaises(Exception):
			self.m.mark_card_payment_cancelled("T2")
		self.assertEqual([self.first.status, self.second.status], ["Timed Out", "Timed Out"])

	def test_cash_closes_existing_superseded_timeout_after_recheck(self):
		self.second.status = "Cancelled"
		self.h.assert_no_open_card_attempts("S1", [])
		self.assertEqual(self.first.status, "Cancelled")
		self.b.api.recheck_transaction.assert_any_call("T1")

	def test_cash_still_refuses_latest_timeout_and_late_approval(self):
		with self.assertRaisesRegex(Exception, "still open"):
			self.h.assert_no_open_card_attempts("S1", [])
		self.assertEqual(self.first.status, "Timed Out")
		self.second.status = "Cancelled"
		def approve_first(name):
			if name == "T1":
				self.first.status = "Approved"
			return self.recheck(name)
		self.b.api.recheck_transaction.side_effect = approve_first
		with self.assertRaisesRegex(Exception, "was approved"):
			self.h.assert_no_open_card_attempts("S1", [])

	def test_discard_keeps_audit_and_clears_invoice_links(self):
		self.second.status = "Cancelled"
		deleted_with = []
		self.delete.side_effect = lambda *a, **kw: deleted_with.extend(t.invoice for t in self.transactions.values())
		self.r.discard_sale("S1", "browser-1")
		self.delete.assert_called_once_with("Sales Invoice", "S1", ignore_permissions=True)
		self.assertEqual(deleted_with, [None, None])
		self.assertEqual(set(self.transactions), {"T1", "T2"})
		for t in self.transactions.values():
			self.assertIn("discarded Sales Invoice S1", t.add_comment.call_args.args[1])

	def test_discard_refuses_approved_pending_and_unreachable(self):
		for status in ("Approved", "Pending"):
			self.first.status = status
			with self.assertRaises(Exception):
				self.r.discard_sale("S1", "browser-1")
		self.first.status = "Cancelled"
		self.c.client.list_card_transactions.side_effect = manual.MockHelcimError("offline")
		with self.assertRaisesRegex(Exception, "Could not check Helcim"):
			self.r.discard_sale("S1", "browser-1")
		self.delete.assert_not_called()
		self.assertEqual(self.first.invoice, "S1")
		self.assertEqual(self.second.invoice, "S1")

	def legacy(self):
		self.inv.update(retail_web_register=0, retail_device_id=None, retail_cart=None)

	def test_legacy_card_draft_is_listed_and_can_be_discarded(self):
		self.legacy()
		rows = self.r.list_parked("Register", "fresh-browser")
		listed = [r for r in rows if r.name == "S1"]
		self.assertTrue(listed)
		self.assertEqual(listed[0].card_draft, 1)
		self.r.discard_sale("S1", "fresh-browser")
		self.delete.assert_called_once()

	def test_legacy_draft_can_be_retrieved_without_saved_cart(self):
		self.legacy()
		result = self.r.retrieve_sale("S1", "fresh-browser")
		self.assertEqual(result["cart"]["items"][0]["item_code"], "ITEM")
		self.assertEqual(result["card_attempt"]["status"], "Timed Out")
		self.assertEqual(self.inv.retail_device_id, "fresh-browser")

	def test_legacy_discard_refuses_unapproved_states_and_unrelated_drafts(self):
		self.legacy()
		for status in ("Approved", "Pending", "Declined"):
			self.first.status = status
			with self.assertRaises(Exception):
				self.r.discard_sale("S1", "browser-1")
		self.transactions.clear()
		with self.assertRaisesRegex(Exception, "no longer a draft"):
			self.r.discard_sale("S1", "browser-1")
		self.delete.assert_not_called()

	def test_auto_restore_requires_matching_device_and_cashier(self):
		restored = self.h.open_card_attempt("Register", "browser-1")
		self.assertEqual(restored["name"], "S1")
		self.assertIsNone(self.h.open_card_attempt("Register", "fresh-browser"))
		self.assertIsNone(self.h.open_card_attempt("Register", None))
		self.inv.owner = "another@example.com"
		self.assertIsNone(self.h.open_card_attempt("Register", "browser-1"))
		self.inv.owner = "cashier@example.com"
		self.inv.retail_device_id = None
		self.assertIsNone(self.h.open_card_attempt("Register", "browser-1"))
		self.assertEqual([r.name for r in self.h.recoverable_card_drafts("Register", "browser-1")], ["S1"])

	def test_late_approval_after_discard_is_flagged(self):
		self.first.invoice = None
		self.first.status = "Approved"
		frappe.db.get_value.side_effect = lambda *a, **kw: self.h.DISCARDED_PREFIX + "S1; by cashier@example.com; at now"
		self.h.flag_discarded_sale_approval(self.first)
		self.assertEqual(self.first.orphan_approval, 1)
		self.assertEqual(self.first.reconciliation_status, "Needs Review")


def _original_get_draft():
	from retail_store.pos.register import _get_draft
	return _get_draft


ORIGINAL_GET_DRAFT = _original_get_draft()
