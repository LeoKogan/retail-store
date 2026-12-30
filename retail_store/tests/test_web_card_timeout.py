import sys
import types
import unittest
from contextlib import ExitStack
from datetime import timedelta
from unittest.mock import Mock, patch

import frappe


class TestWebCardTimeout(unittest.TestCase):
	"""All Helcim calls are mocked; these tests never contact a terminal."""

	def setUp(self):
		from retail_store.pos import helcim
		from frappe.utils import now_datetime

		self.h = helcim
		self.stack = ExitStack()
		self.addCleanup(self.stack.close)
		self.setting = 30
		self.txn = frappe._dict(
			name="T1", status="Pending", transaction_type="Purchase",
			creation=now_datetime(), amount=20, transaction_id="100",
		)
		self.txn.save = Mock()
		self.inv = frappe._dict(
			name="S1", doctype="Sales Invoice", docstatus=0, pos_profile="Register", payments=[]
		)
		self.previous = True
		self.api = types.ModuleType("helcim_integration.api.pos")
		self.api.get_pos_context = Mock(return_value={"timeout_seconds": 30})
		self.api.get_status = Mock(side_effect=lambda t: self.status())
		self.api.recheck_transaction = Mock(side_effect=lambda t: self.status())
		self.api.start_purchase = Mock(return_value={"status": "Pending", "transaction": "T2"})
		self.api._status_payload = Mock(side_effect=lambda t: self.status())
		self.api._payment_already_applied = Mock(side_effect=lambda inv, txn: any(
			p.get("helcim_transaction") == txn.name for p in inv.payments))
		def apply(inv, txn):
			inv.payments.append(frappe._dict(mode_of_payment="Helcim Card", amount=txn.amount,
											helcim_transaction=txn.name, reference_no=txn.transaction_id))
		self.api._apply_payment_row = Mock(side_effect=apply)
		root = types.ModuleType("helcim_integration")
		api_pkg = types.ModuleType("helcim_integration.api")
		root.api = api_pkg
		api_pkg.pos = self.api
		self.put(patch.dict(sys.modules, {
			"helcim_integration": root, "helcim_integration.api": api_pkg,
			"helcim_integration.api.pos": self.api,
		}))
		db = Mock()
		db.exists.return_value = True
		db.get_single_value.side_effect = lambda dt, field: self.setting
		db.get_value.side_effect = lambda dt, name, field=None, **kw: (
			self.txn.status if dt == "Helcim Transaction" else name)
		self.put(patch.object(frappe, "db", db))
		self.put(patch.object(frappe, "get_installed_apps", return_value=["helcim_integration"], create=True))
		def get_doc(dt, name, **kw):
			return self.txn if dt == "Helcim Transaction" else self.inv
		self.put(patch.object(frappe, "get_doc", side_effect=get_doc, create=True))
		self.put(patch.object(frappe, "get_all", side_effect=lambda *a, **k: [self.txn] if self.previous else [], create=True))
		self.put(patch("retail_store.pos.access.require_till"))
		self.put(patch("retail_store.pos.access.check_profile"))
		self.put(patch("retail_store.pos.register.require_open_register"))
		self.put(patch("retail_store.pos.register._load_sale", return_value=self.inv))
		self.build = self.put(patch("retail_store.pos.register._build_invoice", return_value=self.inv))
		self.inv.is_new = lambda: False
		self.inv.save = Mock()
		self.put(patch("retail_store.pos.register._invoice_payload", side_effect=lambda d: {
			"name": d.name, "grand_total": 20, "payments": list(d.payments)}))
		self.put(patch.object(helcim, "_drop_unapproved_helcim"))

	def put(self, p):
		return self.stack.enter_context(p)

	def status(self):
		return {"transaction": "T1", "status": self.txn.status, "invoice": "S1", "invoice_doctype": "Sales Invoice"}

	def age(self, seconds):
		from frappe.utils import now_datetime
		self.txn.creation = now_datetime() - timedelta(seconds=seconds)

	def retry(self):
		return self.h.start_card_payment(cart={"name": "S1", "pos_profile": "Register"}, amount=20)

	def test_boot_timeout_sources_and_fallback(self):
		self.api.get_pos_context.return_value = {"timeout_seconds": 45}
		self.assertEqual(self.h.get_card_timeout_seconds("S1", "Sales Invoice"), 45)
		self.api.get_pos_context.return_value = {}
		self.setting = 50
		self.assertEqual(self.h.get_card_timeout_seconds("S1", "Sales Invoice"), 50)
		self.setting = 0
		self.assertEqual(self.h.get_card_timeout_seconds("S1", "Sales Invoice"), 30)
		self.api.get_pos_context.return_value = {"timeout_seconds": 120}
		self.assertEqual(self.h.get_card_timeout_seconds("S1", "Sales Invoice"), 30)
		self.assertEqual(self.h.get_card_timeout_seconds(), 30)

	def test_waits_for_configured_time_and_grace(self):
		for elapsed in (29, 30, 32):
			self.age(elapsed)
			self.assertEqual(self.h.poll_card_payment("T1")["status"], "Pending")
		self.age(34)
		result = self.h.poll_card_payment("T1")
		self.assertEqual(result["status"], "Timed Out")
		self.assertNotIn("No charge", result["message"])

	def test_end_wait_records_late_approval_once(self):
		self.txn.status = "Timed Out"
		self.api.recheck_transaction.side_effect = lambda t: self.approve()
		result = self.h.end_card_wait("T1", reason="cancel")
		self.assertEqual(result["status"], "Approved")
		self.h.poll_card_payment("T1", final=1)
		self.assertEqual(len(self.inv.payments), 1)
		self.api._apply_payment_row.assert_called_once()

	def approve(self):
		self.txn.status = "Approved"
		return self.status()

	def test_cancel_webhook_is_reported_as_no_charge(self):
		self.txn.status = "Cancelled"
		result = self.h.end_card_wait("T1", reason="cancel")
		self.assertEqual(result["message"], "Card payment cancelled. No charge.")
		self.assertEqual(self.inv.payments, [])

	def test_cancelling_wait_does_not_end_active_transaction(self):
		result = self.h.end_card_wait("T1", reason="cancel")
		self.assertEqual(result["status"], "Pending")
		self.assertEqual(self.txn.status, "Pending")

	def test_retry_records_previous_approval_without_new_charge(self):
		self.txn.status = "Timed Out"
		self.api.recheck_transaction.side_effect = lambda t: self.approve()
		result = self.retry()
		self.api.recheck_transaction.assert_called_once_with("T1")
		self.assertEqual(result["message"], "Previous card attempt was approved, payment recorded.")
		self.assertEqual(len(self.inv.payments), 1)
		self.build.assert_not_called()
		self.api.start_purchase.assert_not_called()

	def test_retry_blocked_while_unknown(self):
		for status in ("Pending", "Timed Out"):
			self.txn.status = status
			result = self.retry()
			self.assertTrue(result["retry_blocked"])
			self.assertEqual(result["message"], "Status unknown – check the reader before retrying")
		self.api.start_purchase.assert_not_called()

	def test_retry_allowed_after_cancelled(self):
		self.txn.status = "Cancelled"
		result = self.retry()
		self.api.recheck_transaction.assert_called_once_with("T1")
		self.api.start_purchase.assert_called_once()
		self.assertEqual(result["timeout_seconds"], 30)

	def test_failed_recheck_prevents_retry(self):
		self.api.recheck_transaction.side_effect = RuntimeError("mock lookup failure")
		with self.assertRaises(RuntimeError):
			self.retry()
		self.api.start_purchase.assert_not_called()
