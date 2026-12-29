import unittest
from datetime import timedelta
from unittest.mock import patch

import frappe


class TestWebCardTimeout(unittest.TestCase):
	def _poll(self, seconds):
		from frappe.utils import now_datetime
		from retail_store.pos import helcim

		class Txn(frappe._dict):
			def save(self, **kwargs):
				self.saved = True

		txn = Txn(
			status="Pending",
			transaction_type="Purchase",
			creation=now_datetime() - timedelta(seconds=seconds),
		)
		status = {
			"transaction": "MOCK",
			"status": "Pending",
			"invoice": "MOCK-INVOICE",
			"invoice_doctype": "Sales Invoice",
		}
		with patch.object(frappe, "get_doc", return_value=txn), \
			patch("helcim_integration.api.pos.get_status", return_value=status), \
			patch("retail_store.pos.access.require_till"), \
			patch.object(frappe.db, "exists", return_value=True), \
			patch.object(helcim, "_drop_unapproved_helcim") as drop:
			result = helcim.poll_card_payment("MOCK")
		return result, txn, drop

	def test_still_waiting_before_60_seconds(self):
		result, txn, drop = self._poll(59)
		self.assertEqual(result["status"], "Pending")
		drop.assert_not_called()

	def test_timeout_at_60_seconds_removes_unapproved_payment(self):
		result, txn, drop = self._poll(60)
		self.assertEqual(result["status"], "Timed Out")
		self.assertEqual(result["message"], "Terminal timed out, no charge")
		self.assertTrue(txn.saved)
		drop.assert_called_once_with("Sales Invoice", "MOCK-INVOICE")
