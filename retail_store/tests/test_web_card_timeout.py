import sys
import types
import unittest
from contextlib import ExitStack
from datetime import timedelta
from unittest.mock import Mock, patch

try:
	import frappe
except ImportError as error:
	raise unittest.SkipTest("needs a bench") from error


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
		self.txn.add_comment = Mock()
		self.inv = frappe._dict(
			flags=frappe._dict(),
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
		self.put(patch.object(helcim, "require_till"))
		self.put(patch.object(helcim, "card_mode", return_value="Helcim Card"))
		self.put(patch("retail_store.pos.register._need_shift", return_value=frappe._dict(name="OPEN-1")))
		self.put(patch("retail_store.pos.register._get_draft", return_value=self.inv))
		self.build = self.put(patch("retail_store.pos.register._build_invoice", return_value=self.inv))
		self.inv.save = Mock()
		self.put(patch("retail_store.pos.register._invoice_payload", side_effect=lambda d: {
			"name": d.name, "grand_total": 20, "payments": list(d.payments),
			"remaining": 20 - sum(p.amount for p in d.payments)}))

	def put(self, p):
		return self.stack.enter_context(p)

	def status(self):
		return {"transaction": "T1", "status": self.txn.status, "invoice": "S1", "invoice_doctype": "Sales Invoice"}

	def age(self, seconds):
		from frappe.utils import now_datetime
		self.txn.creation = now_datetime() - timedelta(seconds=seconds)

	def retry(self):
		return self.h.start_card_payment(cart={"name": "S1", "pos_profile": "Register"}, amount=20)

	def test_timeout_comes_from_the_settings(self):
		for value, expected in ((45, 45), (0, 30), (None, 30), ("x", 30)):
			self.setting = value
			self.assertEqual(self.h.timeout_seconds(), expected)

	def test_charge_missing_from_the_payments_blocks_the_sale(self):
		self.txn.status = "Approved"
		with self.assertRaises(Exception):
			self.h.assert_no_open_card_attempts("S1", [])
		self.h.assert_no_open_card_attempts("S1", [frappe._dict(helcim_transaction="T1")])

	def test_draft_with_a_charge_is_not_thrown_away(self):
		for status in ("Approved", "Pending"):
			self.txn.status = status
			with self.assertRaises(Exception):
				self.h.assert_no_live_card_attempt("S1")
		for status in ("Cancelled", "Timed Out"):
			self.txn.status = status
			self.h.assert_no_live_card_attempt("S1")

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
		with patch("retail_store.pos.helcim_manual_cancel._lookup", side_effect=lambda t: self.approve()):
			result = self.retry()
		self.assertEqual(result["message"], "Previous card attempt was approved, payment recorded.")
		self.assertEqual(len(self.inv.payments), 1)
		self.build.assert_not_called()
		self.api.start_purchase.assert_not_called()

	def test_retry_blocked_while_pending(self):
		self.txn.status = "Pending"
		with patch("retail_store.pos.helcim_manual_cancel._lookup", side_effect=lambda t: self.status()):
			result = self.retry()
		self.assertTrue(result["retry_blocked"])
		self.api.start_purchase.assert_not_called()

	def test_retry_allowed_after_timed_out_when_not_approved(self):
		self.txn.status = "Timed Out"
		with patch("retail_store.pos.helcim_manual_cancel._lookup", side_effect=lambda t: self.status()):
			result = self.retry()
		self.api.start_purchase.assert_called_once()
		self.assertEqual(result["transaction"], "T2")

	def test_retry_allowed_after_cancelled(self):
		self.txn.status = "Cancelled"
		with patch("retail_store.pos.helcim_manual_cancel._lookup", side_effect=lambda t: self.status()):
			result = self.retry()
		self.api.start_purchase.assert_called_once()
		self.assertEqual(result["timeout_seconds"], 30)

	def test_failed_recheck_prevents_retry(self):
		with patch("retail_store.pos.helcim_manual_cancel._lookup", side_effect=RuntimeError("mock lookup failure")):
			result = self.retry()
		self.assertTrue(result.get("retry_blocked"))
		self.api.start_purchase.assert_not_called()

	def test_resend_starts_new_attempt_when_not_approved(self):
		self.txn.status = "Timed Out"
		with patch("retail_store.pos.helcim_manual_cancel._lookup", side_effect=lambda t: self.status()):
			result = self.h.resend_card_payment("T1", cart={"name": "S1", "pos_profile": "Register"}, amount=20)
		self.api.start_purchase.assert_called_once()
		self.assertEqual(self.api.start_purchase.call_args.args[0], "S1")
		self.assertEqual(result["transaction"], "T2")

	def test_resend_records_payment_when_previous_approved(self):
		self.txn.status = "Timed Out"
		with patch("retail_store.pos.helcim_manual_cancel._lookup", side_effect=lambda t: self.approve()):
			result = self.h.resend_card_payment("T1", cart={"name": "S1", "pos_profile": "Register"}, amount=20)
		self.assertEqual(result["status"], "Approved")
		self.assertTrue(result.get("previous_approved"))
		self.assertEqual(len(self.inv.payments), 1)
		self.api.start_purchase.assert_not_called()

	def test_resend_refuses_when_helcim_unreachable(self):
		self.txn.status = "Timed Out"
		with patch("retail_store.pos.helcim_manual_cancel._lookup", side_effect=RuntimeError("offline")):
			with self.assertRaises(Exception):
				self.h.resend_card_payment("T1", cart={"name": "S1", "pos_profile": "Register"}, amount=20)
		self.api.start_purchase.assert_not_called()

	def test_resend_refuses_while_reader_pending(self):
		self.txn.status = "Pending"
		with patch("retail_store.pos.helcim_manual_cancel._lookup", side_effect=lambda t: self.status()):
			with self.assertRaises(Exception):
				self.h.resend_card_payment("T1", cart={"name": "S1", "pos_profile": "Register"}, amount=20)
		self.api.start_purchase.assert_not_called()

	def test_discard_allowed_after_timeout_confirmed_not_approved(self):
		self.txn.status = "Timed Out"
		with patch("retail_store.pos.helcim_manual_cancel._lookup", side_effect=lambda t: self.status()):
			self.h.assert_discard_card_attempts("S1")
		self.txn.status = "Cancelled"
		with patch("retail_store.pos.helcim_manual_cancel._lookup", side_effect=lambda t: self.status()) as lookup:
			self.h.assert_discard_card_attempts("S1")
		lookup.assert_called_once_with("T1")

	def test_discard_refused_when_approved_pending_or_unreachable(self):
		for status in ("Approved", "Pending"):
			self.txn.status = status
			with self.assertRaises(Exception):
				self.h.assert_discard_card_attempts("S1")
		self.txn.status = "Timed Out"
		with patch("retail_store.pos.helcim_manual_cancel._lookup", side_effect=lambda t: self.approve()):
			with self.assertRaises(Exception):
				self.h.assert_discard_card_attempts("S1")
		with patch("retail_store.pos.helcim_manual_cancel._lookup", side_effect=RuntimeError("offline")):
			with self.assertRaises(Exception):
				self.h.assert_discard_card_attempts("S1")
