import sys
import types
import unittest
from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import Mock, patch

try:
	import frappe
except ImportError as error:
	raise unittest.SkipTest("needs a bench") from error


class Row(dict):
	def __getattr__(self, key):
		return self.get(key)

	def __setattr__(self, key, value):
		self[key] = value


def match(row, key, wanted):
	value = row.get(key)
	if isinstance(wanted, (list, tuple)) and len(wanted) == 2:
		op, arg = wanted
		if op == "in":
			return value in arg
		if op == "=":
			return value == arg
		if op == ">=":
			return value is not None and str(value) >= str(arg)
		if op == "between":
			return value is not None and str(arg[0]) <= str(value) <= str(arg[1])
		if op == "like":
			import fnmatch
			return fnmatch.fnmatchcase(str(value or ""), str(arg).replace("%", "*"))
		raise AssertionError(op)
	return value == wanted


class HelcimError(Exception):
	pass


class TestHelcimCloseCheck(unittest.TestCase):
	def setUp(self):
		from retail_store.pos import access, cash, close_preview, helcim, helcim_close_check, helcim_reconciliation

		self.c = helcim_close_check
		self.cash = cash
		self.cp = close_preview
		self.h = helcim
		self.hr = helcim_reconciliation
		self.stack = ExitStack()
		self.addCleanup(self.stack.close)
		from retail_store.pos import helcim_manual_cancel, register  # noqa: F401

		# Keep the existing module objects even if a scoped module patch restores
		# an earlier mapping. Later tests may still refer to these modules.
		saved_modules = {
			name: module for name, module in sys.modules.items()
			if name == "retail_store" or name.startswith("retail_store.")
		}
		original_api = helcim._api

		def restore_retail_modules():
			sys.modules.update(saved_modules)
			for name, module in saved_modules.items():
				if "." in name:
					parent, child = name.rsplit(".", 1)
					if parent in saved_modules:
						setattr(saved_modules[parent], child, module)
			helcim._api = original_api
			helcim_manual_cancel._api = original_api

		self.stack.callback(restore_retail_modules)
		self.opening = Row(
			name="OPEN-1", pos_profile="Register", company="Company", user="cashier@example.com",
			period_start_date="2026-12-29 09:00:00", docstatus=1, status="Open",
			balance_details=[], flags=Row(),
		)
		self.data = {
			"Comment": [], "Helcim Transaction": [],
			"Helcim Terminal": [Row(pos_profile="Register", device_code="433S")],
			"Sales Invoice": [Row(name="DRAFT", docstatus=0, payments=[])],
			"Sales Invoice Payment": [], "POS Invoice Payment": [],
			"POS Opening Entry": [self.opening],
		}
		self.remote = {}
		self.offline = False
		self.fail_list_only = False

		def get_all(dt, filters=None, fields=None, pluck=None, or_filters=None, **kw):
			rows = list(self.data.get(dt, []))
			rows = [r for r in rows if all(match(r, k, v) for k, v in (filters or {}).items())]
			if or_filters:
				rows = [r for r in rows if any(match(r, k, [op, v]) for k, op, v in or_filters)]
			return [r.get(pluck) for r in rows] if pluck else rows

		def find(dt, name):
			if isinstance(name, dict):
				return next((r for r in self.data.get(dt, []) if all(match(r, k, v) for k, v in name.items())), None)
			return next((r for r in self.data.get(dt, []) if r.get("name") == name), None)

		def get_value(dt, name, field=None, **kw):
			row = find(dt, name)
			return row.get(field) if row is not None else None

		def set_value(dt, name, field, value=None, **kw):
			row = find(dt, name)
			row.update(field if isinstance(field, dict) else {field: value})

		settings = {"mode_of_payment": "Helcim Card", "enabled": 1, "company": "Company"}
		self.db = SimpleNamespace(
			get_value=get_value, set_value=set_value, exists=lambda *a, **k: True,
			get_single_value=lambda dt, field: settings.get(field), commit=Mock(),
			sql=lambda *a, **k: [("0",)],  # Blind Cash Count is off
		)

		def get_doc(dt, name=None, **kw):
			if isinstance(dt, dict):
				row = Row(dt)
				def insert(**kwargs):
					row.name = "C" + str(len(self.data[row.doctype]) + 1)
					self.data[row.doctype].append(row)
					return row
				row.insert = insert
				return row
			row = find(dt, name)
			if row is None:
				raise KeyError((dt, name))
			return row

		def put(p):
			return self.stack.enter_context(p)
		self.put = put
		put(patch.object(frappe, "db", self.db))
		put(patch.object(frappe, "get_all", side_effect=get_all, create=True))
		put(patch.object(frappe, "get_doc", side_effect=get_doc, create=True))
		put(patch.object(frappe, "get_meta", return_value=SimpleNamespace(has_field=lambda n: True), create=True))
		put(patch.object(frappe, "session", Row(user="cashier@example.com"), create=True))
		put(patch.object(frappe, "local", Row(message_log=[]), create=True))
		put(patch.object(frappe, "get_roles", side_effect=lambda user=None: {
			"cashier@example.com": ["Sales Associate"],
			"manager@example.com": ["Store Manager"],
		}.get(user or frappe.session.user, []), create=True))
		put(patch.object(helcim_reconciliation, "now_datetime", return_value="2026-12-29 23:00:00"))
		put(patch.object(self.c, "now_datetime", return_value="2026-12-29 23:00:00"))
		put(patch.object(self.c, "now", return_value="2026-12-29 23:00:00"))
		put(patch.object(self.c, "get_system_timezone", return_value="America/Edmonton"))
		put(patch.object(close_preview, "session_invoices", side_effect=lambda o: [
			i.name for i in self.data["Sales Invoice"] if i.docstatus == 1
		]))
		put(patch.object(access, "require_till"))
		put(patch.object(access, "check_profile"))
		put(patch.object(self.c, "_failure", side_effect=lambda errors, exc: errors.append(repr(exc))))

		api = types.ModuleType("helcim_integration.api.pos")
		self.api = api

		def decision(doc, payload, invoice):
			return SimpleNamespace(new_status="Approved", apply_payment=True, orphan=False)

		def apply(inv, doc):
			inv.payments = list(inv.payments or []) + [{"helcim_transaction": doc.name}]

		api._decision_for_payload = Mock(side_effect=decision)
		api._apply_payment_row = Mock(side_effect=apply)
		api._apply_refund_row = Mock(side_effect=apply)

		def permission(doc):
			if not doc.invoice:
				raise PermissionError("discarded draft")
		api._assert_can_view_transaction = Mock(side_effect=permission)

		def recheck(name):
			doc = get_doc("Helcim Transaction", name)
			api._assert_can_view_transaction(doc)
			if not self.offline:
				for remote in self.remote.values():
					if remote.get("invoiceNumber") == doc.invoice_number and remote["status"] == "APPROVED":
						inv = find("Sales Invoice", doc.invoice) if doc.invoice else None
						d = api._decision_for_payload(doc, remote, inv)
						doc.status = "Approved"
						doc.transaction_id = str(remote["transactionId"])
						doc.approved_at = remote["dateCreated"]
						helcim.flag_discarded_sale_approval(doc)
						if d.apply_payment and inv is not None and not inv.docstatus:
							api._apply_payment_row(inv, doc)
			return {"transaction": name, "status": doc.status, "invoice": doc.invoice}

		api.recheck_transaction = Mock(side_effect=recheck)
		self.client = Mock()

		def listing(**kw):
			if self.offline or self.fail_list_only:
				raise HelcimError("offline")
			rows = list(self.remote.values())
			if kw.get("invoice_number"):
				rows = [r for r in rows if r.get("invoiceNumber") == kw["invoice_number"]]
			return Row(data=rows)

		self.client.list_card_transactions.side_effect = listing
		def get_transaction(tid):
			if self.offline:
				raise HelcimError("offline")
			return Row(data=self.remote.get(str(tid)))
		self.client.get_card_transaction.side_effect = get_transaction
		api.get_client = Mock(return_value=self.client)
		client_mod = types.ModuleType("helcim_integration.api.client")
		client_mod.HelcimError = HelcimError
		state = types.ModuleType("helcim_integration.api.state")
		state.APPROVED = "Approved"
		state.extract_transactions = lambda data: data if isinstance(data, list) else ([data] if data else [])
		state.map_helcim_status = lambda s: {"APPROVED": "Approved", "DECLINED": "Declined"}.get(s)
		state.pick_transaction = lambda rows, invoice_number, amount=None: next(
			(r for r in rows if r.get("invoiceNumber") == invoice_number), None)
		root = types.ModuleType("helcim_integration")
		pkg = types.ModuleType("helcim_integration.api")
		root.api = pkg
		pkg.pos = api
		put(patch.dict(sys.modules, {
			"helcim_integration": root, "helcim_integration.api": pkg,
			"helcim_integration.api.pos": api, "helcim_integration.api.client": client_mod,
			"helcim_integration.api.state": state,
		}))
		put(patch.object(helcim, "_api", return_value=api))
		from retail_store.pos import helcim_manual_cancel
		put(patch.object(helcim_manual_cancel, "_api", return_value=api))

		self.closing = Row(flags=Row(), payment_reconciliation=[], pos_opening_entry="OPEN-1",
						   grand_total=0, status="Submitted", name="CLOSE-1")
		self.closing.insert = Mock()
		self.closing.submit = Mock(side_effect=lambda: self.c.before_closing_submit(self.closing))
		self.closing.add_comment = Mock()
		modname = "erpnext.accounts.doctype.pos_closing_entry.pos_closing_entry"
		closing_mod = types.ModuleType(modname)
		closing_mod.make_closing_entry_from_opening = Mock(return_value=self.closing)
		put(patch.dict(sys.modules, {modname: closing_mod}))
		put(patch.object(cash, "_load_open_entry", return_value=self.opening))
		put(patch.object(cash, "_profile_modes", return_value=[]))
		put(patch.object(cash, "_company_currency", return_value="CAD"))
		put(patch.object(frappe, "parse_json", side_effect=lambda v: v, create=True))

	def txn(self, name="T1", status="Cancelled", **kw):
		row = Row(name=name, status=status, transaction_type="Purchase", amount=20,
				  invoice="DRAFT", invoice_doctype="Sales Invoice", invoice_number=name + "-A1",
				  transaction_id=None, pos_profile="Register", device_code="433S",
				  creation="2026-12-29 10:00:00", company="Company", reconciliation_note="")
		row.update(kw)
		self.data["Helcim Transaction"].append(row)
		return row

	def approve(self, txn=None, tid="100", **kw):
		row = dict(transactionId=tid, invoiceNumber=txn.invoice_number if txn else "UNKNOWN",
				   status="APPROVED", type="purchase", amount=20, dateCreated="2026-12-29 10:05:00")
		row.update(kw)
		self.remote[str(tid)] = row
		return row

	def close(self):
		return self.cash.close_register("OPEN-1")

	def acknowledge(self, key="local:T1", note="Refunded in Helcim"):
		frappe.session.user = "manager@example.com"
		return self.c.acknowledge_close_card("OPEN-1", key, note)

	def test_cancelled_attempt_later_approved_blocks_close_until_manager_acknowledges(self):
		t = self.txn()
		self.assertFalse(self.c.check_close(self.opening).get("card_close_blocked"))
		self.approve(t)
		r = self.c.check_close(self.opening)
		self.assertTrue(r["card_close_blocked"])
		self.assertFalse(r["can_acknowledge_cards"])
		item = r["unmatched_transactions"][0]
		self.assertEqual(len(r["unmatched_transactions"]), 1)
		self.assertEqual(item["warning"], "Card approved by Helcim after cancel. No sale recorded. Refund or attach to a sale.")
		self.assertEqual(item["status"], "Approved – no sale")
		self.assertEqual(item["transaction"], "T1")
		self.assertEqual(item["transaction_id"], "100")
		self.assertEqual(t.invoice, "DRAFT")
		self.assertEqual(t.reconciliation_status, "Needs Review")
		self.assertIn(self.c.LATE_WARNING, t.reconciliation_note)
		self.assertEqual(self.data["Sales Invoice"][0].payments, [])
		self.api._apply_payment_row.assert_not_called()

		with self.assertRaises(Exception):
			self.close()
		self.closing.insert.assert_not_called()
		with self.assertRaises(Exception):
			self.c.before_closing_submit(self.closing)
		with self.assertRaises(Exception):
			self.c.acknowledge_close_card("OPEN-1", "local:T1", "Cashier note")
		with self.assertRaises(Exception):
			self.acknowledge(note="   ")
		self.acknowledge()
		frappe.session.user = "cashier@example.com"
		r = self.c.check_close(self.opening)
		self.assertFalse(r["card_close_blocked"])
		self.assertTrue(r["unmatched_transactions"][0]["acknowledged"])
		self.close()
		self.closing.submit.assert_called_once()

	def test_approval_first_seen_at_submit_blocks_close(self):
		t = self.txn(status="Timed Out")
		self.assertFalse(self.c.check_close(self.opening).get("card_close_blocked"))
		self.approve(t)
		with self.assertRaises(Exception):
			self.close()
		self.assertTrue(self.c.check_close(self.opening)["card_close_blocked"])
		self.closing.submit.assert_not_called()

	def test_rechecks_only_requested_attempts(self):
		rows = [
			self.txn("C", "Cancelled"), self.txn("T", "Timed Out"), self.txn("D", "Declined"),
			self.txn("P", "Pending", transaction_id="400"),
			self.txn("KNOWN", "Declined", transaction_id="500"),
			self.txn("OTHER", "Cancelled", pos_profile="Other", device_code="9999"),
		]
		self.c.check_close(self.opening)
		self.assertEqual({c.args[0] for c in self.api.recheck_transaction.call_args_list}, {"C", "D", "T", "P"})
		for r, tid in zip(rows[1:4], ("101", "102", "400")):
			self.approve(r, tid)
		result = self.c.check_close(self.opening)
		self.assertEqual({i["transaction"] for i in result["card_check_issues"]}, {"T", "D", "P"})
		self.assertEqual(self.data["Sales Invoice"][0].payments, [])
		self.api._apply_payment_row.assert_not_called()

		self.acknowledge("local:T")
		with self.assertRaises(Exception):
			self.close()

	def test_discarded_draft_is_rechecked(self):
		t = self.txn(invoice=None)
		self.data["Comment"].append(Row(reference_doctype="Helcim Transaction", reference_name="T1",
										content="Retail register: discarded Sales Invoice DRAFT; by cashier"))
		self.approve(t)
		r = self.c.check_close(self.opening)
		self.assertTrue(r["card_close_blocked"])
		self.assertIsNone(t.invoice)
		self.assertIn("discarding Sales Invoice DRAFT", t.reconciliation_note)
		self.assertIn(self.c.LATE_WARNING, t.reconciliation_note)
		self.h.flag_discarded_sale_approval(t)
		self.assertIn(self.c.LATE_WARNING, t.reconciliation_note)

	def test_helcim_unreachable_requires_manager_acknowledgement(self):
		t = self.txn()
		self.offline = True
		r = self.c.check_close(self.opening)
		self.assertIn("card check couldn't run", r["card_check_warning"])
		self.assertTrue(r["card_close_blocked"])
		self.assertEqual(t.status, "Cancelled")
		key = r["card_check_issues"][0]["key"]
		with self.assertRaises(Exception):
			self.close()
		with self.assertRaises(Exception):
			self.c.acknowledge_close_card("OPEN-1", key, "No")
		self.acknowledge(key, "Checked the terminal report")
		self.close()
		self.closing.submit.assert_called_once()

	def test_transaction_list_unreachable_and_recovery(self):
		self.fail_list_only = True
		r = self.c.check_close(self.opening)
		old = r["card_check_issues"][0]["key"]
		self.acknowledge(old)
		self.fail_list_only = False
		self.assertNotIn("card_check_warning", self.c.check_close(self.opening))
		self.fail_list_only = True
		r = self.c.check_close(self.opening)
		self.assertTrue(r["card_close_blocked"])
		self.assertNotEqual(old, r["card_check_issues"][0]["key"])

	def test_normal_path_is_unchanged(self):
		t = self.txn("T1", "Approved", transaction_id="100", invoice="S1")
		self.data["Sales Invoice"].append(Row(name="S1", docstatus=1, change_amount=0))
		self.data["Sales Invoice Payment"].append(Row(
			parent="S1", parenttype="Sales Invoice", mode_of_payment="Helcim Card", amount=20,
			reference_no="100", helcim_transaction="T1"))
		cancelled = self.txn("T2", "Cancelled")
		self.approve(t, "100")
		self.approve(cancelled, "101", status="DECLINED")
		before = self.hr.helcim_reconciliation(self.opening)
		after = self.c.check_close(self.opening)
		self.assertEqual(before, after)
		self.assertEqual(after["matched_count"], 1)
		self.assertEqual(self.data["Comment"], [])
		self.close()
		self.closing.submit.assert_called_once()

	def test_session_list_flags_unknown_approved_transactions(self):
		self.approve(tid="200")
		self.approve(tid="201", dateCreated="2026-12-29 08:59:59")
		self.approve(tid="202", status="DECLINED")
		self.approve(tid="203", deviceCode="OTHER")
		self.approve(tid="204", type="verify")
		r = self.c.check_close(self.opening)
		self.assertEqual([i["transaction_id"] for i in r["unmatched_transactions"]], ["200"])
		self.assertEqual(r["unmatched_transactions"][0]["warning"], self.c.REMOTE_WARNING)
		self.assertEqual(self.data["Helcim Transaction"], [])
		with self.assertRaises(Exception):
			self.close()
		self.acknowledge("remote:200")
		self.close()
		self.closing.submit.assert_called_once()

	def test_attaching_to_a_submitted_sale_resolves_flag(self):
		t = self.txn()
		self.approve(t)
		self.assertTrue(self.c.check_close(self.opening)["card_close_blocked"])
		self.data["Sales Invoice"].append(Row(name="ATTACHED", docstatus=1, change_amount=0))
		self.data["Sales Invoice Payment"].append(Row(
			parent="ATTACHED", parenttype="Sales Invoice", mode_of_payment="Helcim Card",
			amount=20, reference_no="100", helcim_transaction="T1"))
		self.assertFalse(self.c.check_close(self.opening).get("card_close_blocked"))

	def test_cashier_cannot_forge_audit_records(self):
		doc = Row(subject=self.c.PREFIX + "{}", name=None)
		with self.assertRaises(Exception):
			self.c.protect_audit(doc, "validate")
		self.c.protect_audit(Row(subject="Ordinary comment"), "validate")

	def test_pagination(self):
		first = [{"transactionId": i + 1} for i in range(1000)]
		client = Mock()
		client.list_card_transactions.return_value = Row(data=first)
		client.request.return_value = Row(data=[{"transactionId": 1001}])
		rows = self.c._remote_transactions(client, "2026-12-29 09:00:00", "2026-12-29 23:00:00")
		self.assertEqual(len(rows), 1001)
		self.assertEqual(client.request.call_args.kwargs["params"]["page"], 2)
