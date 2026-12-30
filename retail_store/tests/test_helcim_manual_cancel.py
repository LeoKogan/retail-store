import sys
import types
import unittest
from unittest.mock import Mock, patch

import frappe

from retail_store.tests import test_web_card_timeout as base


class MockHelcimError(Exception):
	pass


class TestManualCardCancellation(unittest.TestCase):
	"""Manager cancellation tests. All Helcim requests are mocked."""

	def setUp(self):
		self.base = base.TestWebCardTimeout("test_retry_blocked_while_unknown")
		self.base.setUp()
		self.addCleanup(self.base.doCleanups)
		b = self.base
		from retail_store.pos import helcim_manual_cancel

		self.m = helcim_manual_cancel
		self.txn = b.txn
		self.txn.update(
			status="Timed Out", invoice="S1", invoice_doctype="Sales Invoice",
			invoice_number="S1-A1", transaction_id=None, error_message="",
		)
		self.comments = []
		def comment(kind, text, comment_email=None, comment_by=None):
			self.comments.append(frappe._dict(
				reference_name="T1", content=text, comment_by=comment_by,
				creation="2026-12-29 19:40:00",
			))
		self.txn.add_comment = Mock(side_effect=comment)
		self.roles = {
			"cashier@example.com": ["Sales Associate"],
			"manager@example.com": ["Store Manager"],
		}
		frappe.session = frappe._dict(user="cashier@example.com")
		b.put(patch.object(frappe, "session", frappe.session, create=True))
		b.put(patch.object(frappe, "get_roles", side_effect=lambda user=None: self.roles.get(user, []), create=True))

		class AuthError(Exception):
			pass
		b.put(patch.object(frappe, "AuthenticationError", AuthError, create=True))

		def get_value(dt, name, field=None, **kw):
			if dt == "User":
				if field == "enabled":
					return int(name in self.roles)
				if isinstance(name, dict):
					return None
				return name if name in self.roles else None
			return self.txn.status if dt == "Helcim Transaction" else name
		frappe.db.get_value.side_effect = get_value

		cache = {}
		mock_cache = Mock()
		mock_cache.get_value.side_effect = lambda key, **kw: cache.get(key)
		mock_cache.set_value.side_effect = lambda key, value, **kw: cache.__setitem__(key, value)
		mock_cache.delete_value.side_effect = lambda key: cache.pop(key, None)
		b.put(patch.object(frappe, "cache", mock_cache, create=True))

		password = types.ModuleType("frappe.utils.password")
		def check_password(user, pwd, **kw):
			if pwd != "correct-test-password":
				raise AuthError()
			return user
		password.check_password = Mock(side_effect=check_password)
		self.password = password.check_password

		self.remote = None
		self.client = Mock()
		self.client.list_card_transactions.side_effect = lambda **kw: frappe._dict(data=[self.remote] if self.remote else [])
		self.client.get_card_transaction.side_effect = lambda *a, **kw: frappe._dict(data=self.remote or [])
		client_mod = types.ModuleType("helcim_integration.api.client")
		client_mod.HelcimError = MockHelcimError
		state_mod = types.ModuleType("helcim_integration.api.state")
		state_mod.APPROVED = "Approved"
		state_mod.extract_transactions = lambda data: data or []
		state_mod.pick_transaction = lambda rows, **kw: rows[0] if rows else None
		state_mod.map_helcim_status = lambda status: {"APPRV": "Approved", "APPROVED": "Approved"}.get(status)
		b.put(patch.dict(sys.modules, {
			"frappe.utils.password": password,
			"helcim_integration.api.client": client_mod,
			"helcim_integration.api.state": state_mod,
		}))
		b.api.get_client = Mock(return_value=self.client)
		b.api._assert_can_view_transaction = Mock()

		def recheck(name):
			if self.remote and self.remote.get("status") == "APPROVED":
				self.txn.status = "Approved"
			return b.status()
		b.api.recheck_transaction.side_effect = recheck

		original = frappe.get_all
		def get_all(dt, *args, **kw):
			if dt == "Comment":
				return list(self.comments)
			return [b.txn]
		frappe.get_all.side_effect = get_all

	def manager(self):
		frappe.session.user = "manager@example.com"

	def cancel(self, **kw):
		kw.setdefault("reader_cancelled", True)
		return self.m.mark_card_payment_cancelled("T1", **kw)

	def test_reader_confirmation_is_required_for_managers_and_cashiers(self):
		for user in ("manager@example.com", "cashier@example.com"):
			frappe.session.user = user
			with self.assertRaises(Exception):
				self.m.mark_card_payment_cancelled("T1")
			for value in (False, 0, "0", "false", None):
				with self.assertRaises(Exception):
					self.cancel(reader_cancelled=value, manager_user="manager@example.com",
								manager_password="correct-test-password")
			self.assertEqual(self.txn.status, "Timed Out")
		self.assertEqual(self.comments, [])
		self.base.api.recheck_transaction.assert_not_called()

	def test_reader_confirmation_is_saved_in_audit(self):
		self.manager()
		self.cancel()
		expected = "I pressed Cancel on the card reader and it is back to idle."
		self.assertIn(expected, self.txn.error_message)
		self.assertIn(expected, self.comments[0].content)
		row = self.m.manual_cancellations([self.txn])[0]
		self.assertIn(expected, row["note"])
		self.assertEqual(row["time"], self.txn.error_message.rsplit("; at ", 1)[1])

	def test_final_confirmation_recheck_records_approval(self):
		for user in ("manager@example.com", "cashier@example.com"):
			self.txn.status = "Timed Out"
			self.remote = None
			self.base.inv.payments = []
			frappe.session.user = user
			initial = self.m.check_unknown_card_payment("T1")
			self.assertTrue(initial["manual_cancel_allowed"])
			self.base.api.recheck_transaction.reset_mock()

			# The card is approved after the initial check, before confirmation.
			def recheck(name):
				self.assertEqual(self.txn.status, "Timed Out")
				self.txn.status = "Approved"
				return self.base.status()
			self.base.api.recheck_transaction.side_effect = recheck
			result = self.cancel(manager_user="manager@example.com", manager_password="correct-test-password")
			self.base.api.recheck_transaction.assert_called_once_with("T1")
			self.assertEqual(result["status"], "Approved")
			self.assertEqual(len(self.base.inv.payments), 1)
			self.assertEqual(self.comments, [])

			def reset(name):
				return self.base.status()
			self.base.api.recheck_transaction.side_effect = reset

	def test_no_approval_offers_manual_cancellation(self):
		result = self.m.check_unknown_card_payment("T1")
		self.base.api.recheck_transaction.assert_called_once_with("T1")
		self.assertTrue(result["manual_cancel_allowed"])
		self.assertFalse(result["is_card_manager"])
		self.assertEqual(self.txn.status, "Timed Out")

	def test_approval_is_recorded_once(self):
		self.remote = {"status": "APPROVED"}
		result = self.m.check_unknown_card_payment("T1")
		self.assertEqual(result["status"], "Approved")
		self.assertFalse(result["manual_cancel_allowed"])
		self.manager()
		self.assertEqual(self.cancel()["status"], "Approved")
		self.assertEqual(len(self.base.inv.payments), 1)
		self.assertEqual(self.comments, [])

	def test_pending_transaction_id_approval_is_recorded(self):
		self.txn.status = "Pending"
		self.txn.transaction_id = "100"
		self.client.get_card_transaction.side_effect = self._late_remote
		result = self.m.check_unknown_card_payment("T1")
		self.assertEqual(result["status"], "Approved")
		self.assertEqual(len(self.base.inv.payments), 1)

	def _late_remote(self, *args, **kwargs):
		self.remote = {"status": "APPROVED"}
		return frappe._dict(data=self.remote)

	def test_cashier_requires_manager_approval(self):
		result = self.cancel()
		self.assertTrue(result["requires_manager_approval"])
		self.assertEqual(self.txn.status, "Timed Out")
		for user, pwd in [
			("manager@example.com", "wrong"),
			("cashier@example.com", "correct-test-password"),
			("missing@example.com", "correct-test-password"),
		]:
			result = self.cancel(manager_user=user, manager_password=pwd)
			self.assertTrue(result["requires_manager_approval"])
			self.assertEqual(self.txn.status, "Timed Out")
		self.assertEqual(self.comments, [])
		self.assertEqual(frappe.session.user, "cashier@example.com")

		result = self.cancel(manager_user="manager@example.com", manager_password="correct-test-password")
		self.assertEqual(result["status"], "Cancelled")
		self.assertEqual(self.txn.status, "Cancelled")
		self.assertIn("Cancelled after checking reader", self.comments[0].content)
		self.assertIn("manager@example.com", self.comments[0].content)
		self.assertIn("cashier@example.com", self.comments[0].content)
		self.assertNotIn("correct-test-password", self.comments[0].content)
		self.assertEqual(frappe.session.user, "cashier@example.com")

	def test_manager_roles_can_cancel_directly(self):
		for role in ("Store Manager", "Sales Store Manager", "Sales Manager"):
			self.roles["manager@example.com"] = [role]
			self.manager()
			self.txn.status = "Timed Out"
			self.assertEqual(self.cancel()["status"], "Cancelled")
		self.password.assert_not_called()

	def test_late_approval_during_cancel_records_payment(self):
		self.manager()
		self.remote = {"status": "APPROVED"}
		result = self.cancel()
		self.assertEqual(result["status"], "Approved")
		self.assertEqual(len(self.base.inv.payments), 1)
		self.assertEqual(self.comments, [])

	def test_failed_lookup_keeps_attempt_blocked(self):
		self.manager()
		self.client.list_card_transactions.side_effect = MockHelcimError("offline")
		with self.assertRaises(Exception):
			self.m.check_unknown_card_payment("T1")
		with self.assertRaises(Exception):
			self.cancel()
		self.assertEqual(self.txn.status, "Timed Out")
		self.assertEqual(self.comments, [])

	def test_manual_cancel_allows_retry_and_other_payment(self):
		self.manager()
		self.cancel()
		self.base.h.assert_card_attempts_settled({"name": "S1"}, self.base.inv)
		self.base.retry()
		self.base.api.start_purchase.assert_called_once()

	def test_duplicate_cancel_does_not_duplicate_audit(self):
		self.manager()
		self.cancel()
		self.cancel()
		self.assertEqual(len(self.comments), 1)

	def test_daily_close_lists_only_manual_cancellations(self):
		self.manager()
		self.cancel()
		# A later integration update must not erase the audit record.
		self.txn.error_message = ""
		other = frappe._dict(name="T2", status="Cancelled", amount=5, invoice="S2")
		rows = self.m.manual_cancellations([self.txn, other])
		self.assertEqual(len(rows), 1)
		self.assertEqual(rows[0]["transaction"], "T1")
		self.assertEqual(rows[0]["user"], "manager@example.com")
		self.assertEqual(rows[0]["note"], "Cancelled after checking reader. I pressed Cancel on the card reader and it is back to idle.")
		self.assertTrue(rows[0]["time"])
		self.assertEqual(self.m.manual_cancellations([]), [])

	def test_failed_approvals_are_rate_limited(self):
		for _ in range(5):
			self.cancel(manager_user="manager@example.com", manager_password="wrong")
		result = self.cancel(manager_user="manager@example.com", manager_password="correct-test-password")
		self.assertIn("Too many", result["message"])
		self.assertEqual(self.txn.status, "Timed Out")

	def test_permission_check_is_required(self):
		self.manager()
		self.base.api._assert_can_view_transaction.side_effect = PermissionError("denied")
		with self.assertRaises(PermissionError):
			self.cancel()
		self.base.api.recheck_transaction.assert_not_called()
