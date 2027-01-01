"""Offline tests for register slips, discrepancy notifications and the staff menu status."""

import datetime
import html
import importlib.util
import json
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]


class D(dict):
	__getattr__ = dict.get

	def __setattr__(self, key, value):
		self[key] = value


def module(name, **values):
	m = ModuleType(name)
	m.__dict__.update(values)
	m.__path__ = [str(ROOT)] if name == "retail_store" else [str(ROOT / "pos")] if name == "retail_store.pos" else []
	return m


def load(name, relative):
	spec = importlib.util.spec_from_file_location(name, ROOT / relative)
	m = importlib.util.module_from_spec(spec)
	sys.modules[name] = m
	spec.loader.exec_module(m)
	return m


def flt(value, precision=None):
	try:
		value = float(value or 0)
	except (TypeError, ValueError):
		value = 0.0
	return round(value, precision) if precision is not None else value


class RegisterFeatureTest(unittest.TestCase):
	def setUp(self):
		self.callbacks = []
		self.errors = []
		self.threshold = None
		self.docs = {}
		self.events = []
		self.calls = []
		self.now = datetime.datetime(2026, 12, 31, 17, 5)

		class ValidationError(Exception):
			pass

		def throw(message, *args, **kwargs):
			raise ValidationError(message)

		f = module("frappe", ValidationError=ValidationError, throw=throw)
		f._ = lambda value: value
		f.whitelist = lambda *a, **k: a[0] if a and callable(a[0]) else (lambda fn: fn)
		f.flags = SimpleNamespace(mute_messages=False)
		f.session = SimpleNamespace(user="cashier@example.com")
		f.get_roles = lambda user=None: ["Store Manager"]
		f.parse_json = lambda value: json.loads(value) if isinstance(value, str) else value
		f.get_traceback = lambda: "traceback"
		f.log_error = lambda **kw: self.errors.append(kw)
		f.enqueue = Mock()
		f.sendmail = Mock()
		f.get_doc = lambda doctype, name: self.docs[(doctype, name)]
		self.f = f

		def getdate(value=None):
			if value is None:
				return self.now.date()
			if isinstance(value, datetime.datetime):
				return value.date()
			if isinstance(value, datetime.date):
				return value
			return datetime.datetime.fromisoformat(str(value)).date()

		self.profile = D(warehouse="Store Warehouse")
		self.outlet = D(outlet_name="Example Outlet", name="Outlet 1", outlet_address="Outlet Address")
		self.address = D(address_line1="100 Example Street", address_line2="", city="Example City",
			state="AB", pincode="A1A 1A1", country="", phone="")

		def get_value(doctype, name, field="name", **kw):
			self.calls.append((doctype, name, field))
			if doctype == "User":
				return {"cashier@example.com": "Casey Cashier", "manager@example.com": "Morgan Manager"}.get(name)
			if doctype == "Store Outlets":
				return self.outlet
			if doctype == "Address":
				return self.address
			if doctype == "Mode of Payment":
				return "Cash" if name in ("Cash", "Cash Rounding") else "Bank"
			if doctype == "POS Opening Entry":
				return self.opening
			return None

		self.opening = D(name="OPEN-1", docstatus=1, status="Open", pos_profile="Till 1",
			pos_closing_entry=None, period_start_date=datetime.datetime(2026, 12, 31, 9),
			balance_details=[D(opening_amount=100)])
		self.closing = D(name="CLOSE-1", docstatus=1, pos_profile="Till 1", pos_opening_entry="OPEN-1",
			company="Example Company", user="cashier@example.com", creation="2026-12-31 17:05:00",
			payment_reconciliation=[
				D(mode_of_payment="Cash", expected_amount=200, closing_amount=198),
				D(mode_of_payment="Card", expected_amount=50, closing_amount=50),
				D(mode_of_payment="Exchange", expected_amount=10, closing_amount=10),
			])
		self.closed = False
		f.db = SimpleNamespace(
			after_commit=SimpleNamespace(add=self.callbacks.append),
			get_value=get_value,
			get_single_value=lambda *a: self.threshold,
			exists=lambda doctype, filters=None: (
				doctype == "DocType" if doctype == "DocType" else self.closed
			),
		)

		def cached(doctype, name, field):
			return {"company_name": "Example Company", "default_currency": "CAD"}.get(field)

		f.get_cached_value = cached
		f.get_cached_doc = lambda doctype, name: self.profile
		self.saved = True

		def get_all(doctype, filters=None, pluck=None, **kw):
			filters = filters or {}
			if doctype == "Register Cash Count":
				if not self.saved:
					return []
				result = []
				for (dt, name), doc in self.docs.items():
					if dt == doctype and all(doc.get(k) == v for k, v in filters.items()):
						result.append(name)
				order = kw.get("order_by", "")
				if "desc" in order:
					result.sort(key=lambda n: self.docs[(doctype, n)].counted_at, reverse=True)
				return result[:kw["limit_page_length"]] if kw.get("limit_page_length") else result
			if doctype == "Dynamic Link":
				return ["Company Address"] if filters.get("link_doctype") == "Company" else []
			if doctype == "Address":
				return list(filters["name"][1])
			if doctype == "POS Opening Entry":
				return ["OPEN-1"]
			if doctype == "POS Closing Entry":
				return ["CLOSE-1"]
			return []

		f.get_all = get_all
		f.utils = module("frappe.utils", flt=flt, cint=lambda v: int(flt(v)),
			get_datetime=lambda v: v if isinstance(v, datetime.datetime) else datetime.datetime.fromisoformat(str(v)),
			getdate=getdate, now_datetime=lambda: self.now, escape_html=html.escape)

		for kind, name in (("Opening", "COUNT-O"), ("Closing", "COUNT-C")):
			self.docs[("Register Cash Count", name)] = D(
				name=name, count_type=kind, pos_profile="Till 1", company="Example Company",
				pos_opening_entry="OPEN-1", pos_closing_entry="CLOSE-1" if kind == "Closing" else None,
				user="cashier@example.com",
				counted_at="2026-12-31 17:05:00" if kind == "Closing" else "2026-12-31 09:00:00",
				notes="Missing <cash>" if kind == "Closing" else "",
				counted_amount=198 if kind == "Closing" else 100,
				lines=[D(denomination="$20", face_value=20, count=5, amount=100)],
			)
		self.docs[("POS Opening Entry", "OPEN-1")] = self.opening
		self.docs[("POS Closing Entry", "CLOSE-1")] = self.closing

		self.subscribers = {"Email": ["manager@example.com"], "SMS": ["+15550000001"], "missing": []}
		self.notifications = module("retail_store.staff_notifications")
		self.require_till = Mock()
		self.check_profile = Mock()
		self.menu_shift = self.opening
		self.validate = Mock()
		test = self

		class SalesInvoice:
			def validate_pos_opening_entry(self):
				test.validate(self.pos_profile)

		modules = {
			"frappe": f, "frappe.utils": f.utils,
			"retail_store": module("retail_store"),
			"retail_store.pos": module("retail_store.pos"),
			"retail_store.pos.cash": module("retail_store.pos.cash",
				_company_currency=lambda c: "CAD",
				_is_drawer_cash=lambda mode, kind: kind == "Cash" and "rounding" not in mode.lower()),
			"retail_store.pos.exchange": module("retail_store.pos.exchange", EXCHANGE_MODE="Exchange"),
			"retail_store.pos.till_cash": module("retail_store.pos.till_cash",
				get_submitted_movements=lambda opening: [
					D(direction="In", amount=20), D(direction="Out", amount=-15), D(direction="Out", amount=-5)]),
			"retail_store.pos.access": module("retail_store.pos.access",
				require_till=self.require_till, check_profile=self.check_profile),
			"retail_store.pos.helcim_close_check": module("retail_store.pos.helcim_close_check",
				_events=lambda opening: self.events),
			"retail_store.pos.register": module("retail_store.pos.register", _open_shift=lambda: self.menu_shift),
			"erpnext": module("erpnext"), "erpnext.accounts": module("erpnext.accounts"),
			"erpnext.accounts.doctype": module("erpnext.accounts.doctype"),
			"erpnext.accounts.doctype.sales_invoice": module("erpnext.accounts.doctype.sales_invoice"),
			"erpnext.accounts.doctype.sales_invoice.sales_invoice": module(
				"erpnext.accounts.doctype.sales_invoice.sales_invoice", SalesInvoice=SalesInvoice),
		}
		p = patch.dict(sys.modules, modules)
		p.start()
		self.addCleanup(p.stop)
		sys.modules["retail_store.pos.web_denominations"] = load(
			"retail_store.pos.web_denominations", "pos/web_denominations.py")
		self.n = load("retail_store.staff_notifications", "staff_notifications.py")
		sys.modules["retail_store"].staff_notifications = self.n
		self.n.get_subscribers = Mock(side_effect=lambda *a, **k: self.subscribers)
		self.n.send_texts = Mock(return_value=True)
		self.n.deliver = Mock(wraps=self.n.deliver)
		self.s = load("retail_store.pos.register_slip", "pos/register_slip.py")

	def commit(self):
		callbacks, self.callbacks[:] = list(self.callbacks), []
		for callback in callbacks:
			callback()

	def set_difference(self, difference):
		self.closing.payment_reconciliation[0].closing_amount = 200 + difference

	def test_notification_seed_is_for_store_managers_without_extra_recipients(self):
		self.assertEqual(self.n.DEFAULT_TYPES[self.n.REGISTER_DISCREPANCY][1], ["Store Manager"])
		created = []

		def get_doc(data):
			doc = Mock()
			doc.insert.side_effect = lambda **kw: created.append(data)
			return doc

		self.f.db.exists = lambda doctype, name: (
			doctype == "Role" or (doctype == "Staff Notification Type" and name != "Register Discrepancy"))
		self.f.get_doc = get_doc
		seed = load("seed_discrepancy_test", "patches/v0_8/seed_register_discrepancy_notification.py")
		seed.execute()
		self.assertEqual(len(created), 1)
		self.assertEqual(created[0]["notification_name"], "Register Discrepancy")
		self.assertFalse(created[0].get("also_send_to"))
		self.assertEqual(created[0]["allowed_roles"], [{"role": "Store Manager", "allow_email": 1, "allow_sms": 1}])
		self.assertIn("retail_store.patches.v0_8.seed_register_discrepancy_notification",
			(ROOT / "patches.txt").read_text().splitlines())

	def test_only_differences_above_threshold_are_queued_after_commit(self):
		for difference in (0, 1, -1, 0.5):
			self.set_difference(difference)
			self.s.schedule_discrepancy(self.closing)
		self.assertEqual(self.callbacks, [])
		self.assertEqual(self.errors, [])
		for difference in (1.01, -1.01):
			self.set_difference(difference)
			self.s.schedule_discrepancy(self.closing)
		self.f.enqueue.assert_not_called()
		self.commit()
		self.assertEqual(self.f.enqueue.call_count, 2)
		self.f.enqueue.assert_called_with(
			"retail_store.pos.register_slip.send_discrepancy",
			queue="default",
			closing_name="CLOSE-1",
			job_id="register-discrepancy-CLOSE-1",
			deduplicate=True,
		)

	def test_configured_threshold_and_zero(self):
		self.threshold = 5
		self.set_difference(-5)
		self.s.schedule_discrepancy(self.closing)
		self.assertFalse(self.callbacks)
		self.threshold = 0
		self.set_difference(0.05)
		self.s.schedule_discrepancy(self.closing)
		self.assertEqual(len(self.callbacks), 1)

	def test_queue_failures_are_logged_without_raising(self):
		self.f.enqueue.side_effect = RuntimeError("queue unavailable")
		self.s.schedule_discrepancy(self.closing)
		self.commit()
		self.assertEqual(len(self.errors), 1)
		self.f.db.get_single_value = Mock(side_effect=RuntimeError("database unavailable"))
		self.s.schedule_discrepancy(self.closing)
		self.assertEqual(len(self.errors), 2)

	def test_delivery_contains_closing_details_and_card_acknowledgements(self):
		self.events = [
			{"event": "issue", "key": "a", "kind": "late", "transaction": "TX-1", "amount": 36,
				"warning": "Approved - no sale."},
			{"event": "ack", "key": "a", "user": "manager@example.com", "note": "Refund pending"},
			{"event": "issue", "key": "b", "kind": "unavailable", "warning": "Offline warning"},
			{"event": "ack", "key": "b", "user": "manager@example.com", "note": "Offline ack"},
			{"event": "issue", "key": "c", "kind": "remote", "transaction_id": "TX-UNACKNOWLEDGED"},
		]
		self.assertTrue(self.s.send_discrepancy("CLOSE-1"))
		self.assertEqual(self.n.deliver.call_args[0][0], "Register Discrepancy")
		email = self.f.sendmail.call_args.kwargs
		self.assertEqual(email["recipients"], ["manager@example.com"])
		for text in ("Till 1", "OPEN-1", "CLOSE-1", "Casey Cashier", "2026-12-31 17:05",
			"$200.00", "$198.00", "$2.00 short", "$20 x 5", "&lt;cash&gt;",
			"TX-1", "Morgan Manager", "Refund pending"):
			self.assertIn(text, email["message"])
		self.assertNotIn("TX-UNACKNOWLEDGED", email["message"])
		self.assertNotIn("Offline ack", email["message"])
		self.assertEqual(self.n.send_texts.call_args[0][0], ["+15550000001"])
		self.assertIn("$2.00 short", self.n.send_texts.call_args[0][1])
		self.assertEqual(self.errors, [])

	def test_over_balance_cancelled_and_no_subscribers(self):
		self.set_difference(3)
		self.subscribers = {"Email": [], "SMS": ["+15550000001"], "missing": []}
		self.s.send_discrepancy("CLOSE-1")
		self.f.sendmail.assert_not_called()
		self.assertIn("$3.00 over", self.n.send_texts.call_args[0][1])
		self.f.sendmail.reset_mock()
		self.n.send_texts.reset_mock()
		self.subscribers = {"Email": [], "SMS": [], "missing": []}
		self.assertFalse(self.s.send_discrepancy("CLOSE-1"))
		self.closing.docstatus = 2
		self.assertFalse(self.s.send_discrepancy("CLOSE-1"))
		self.f.sendmail.assert_not_called()
		self.n.send_texts.assert_not_called()
		self.assertEqual(self.errors, [])

	def test_worker_failure_is_logged(self):
		self.n.get_subscribers.side_effect = RuntimeError("failed")
		self.assertFalse(self.s.send_discrepancy("CLOSE-1"))
		self.assertEqual(self.errors[0]["title"], "Register discrepancy notification failed")

	def test_opening_and_closing_slips_and_reprint(self):
		opening = self.s.get_slip("Till 1", "Opening", "OPEN-1")
		self.assertEqual(opening["kind"], "Opening")
		self.assertEqual(opening["counted"], 100)
		self.assertEqual(opening["store"], "Example Outlet")
		self.assertEqual(opening["address"], ["100 Example Street", "Example City, AB A1A 1A1"])
		self.assertEqual(opening["cashier"], "Casey Cashier")
		last = self.s.get_slip("Till 1")
		self.assertEqual(last["kind"], "Closing")
		self.assertEqual((last["expected"], last["counted"], last["difference"]), (200, 198, -2))
		self.assertEqual(last["difference_type"], "short")
		self.assertEqual((last["cash_in"], last["cash_out"]), (20, 20))
		self.assertEqual([p["mode_of_payment"] for p in last["payments"]], ["Cash", "Card"])
		self.check_profile.assert_called_with("Till 1")
		self.assertEqual(self.require_till.call_count, 2)
		self.check_profile.side_effect = PermissionError("denied")
		with self.assertRaises(PermissionError):
			self.s.get_slip("Other Till")

	def test_company_address_fallback_and_register_without_cash_count(self):
		self.outlet = None
		self.profile["warehouse"] = None
		self.saved = False
		slip = self.s.get_slip("Till 1", "Closing", "CLOSE-1")
		self.assertEqual(slip["store"], "Example Company")
		self.assertEqual(slip["closing"], "CLOSE-1")
		self.assertFalse(slip["has_denominations"])
		self.assertIn(("Address", "Company Address",
			["address_line1", "address_line2", "city", "state", "pincode", "country", "phone"]), self.calls)
		with self.assertRaises(self.f.ValidationError):
			self.s.get_slip("Till 1", "Unknown")

	def test_supplemental_denominations_do_not_block_valid_counts(self):
		lines = self.s.supplemental_details(json.dumps({"20": 2, "0.25": 1}), 40.25)
		self.assertEqual(sum(line["amount_cents"] for line in lines), 4025)
		self.assertIsNone(self.s.supplemental_details(None, 0))
		self.assertEqual(self.errors, [])
		for details in ({"20": 1}, {"unknown": 1}, {"20": -1}, {"20": 0.5}, []):
			self.assertIsNone(self.s.supplemental_details(details, 40.25))
		self.assertEqual(len(self.errors), 5)

	def test_menu_is_open_only_for_todays_usable_opening(self):
		status = load("retail_store.pos.opening_status", "pos/opening_status.py")
		self.assertTrue(status.menu_register_is_open())
		self.validate.assert_called_once_with("Till 1")

		for field, value, original in (
			("docstatus", 0, 1), ("status", "Closed", "Open"),
			("pos_closing_entry", "CLOSE-1", None),
			("period_start_date", datetime.datetime(2026, 12, 30, 9), self.opening.period_start_date),
		):
			self.opening[field] = value
			self.assertFalse(status.menu_register_is_open(), field)
			self.opening[field] = original
		self.closed = True
		self.assertFalse(status.menu_register_is_open())
		self.closed = False
		self.validate.side_effect = self.f.ValidationError("invalid")
		self.assertFalse(status.menu_register_is_open())
		self.assertFalse(self.f.flags.mute_messages)
		self.menu_shift = None
		self.assertFalse(status.menu_register_is_open())
		self.assertEqual(self.errors, [])

	@unittest.skipUnless(shutil.which("node"), "needs Node")
	def test_frontend_popups_and_slips(self):
		result = subprocess.run(
			["node", str(ROOT / "tests" / "test_register_popups.js")],
			capture_output=True, text=True, timeout=30,
		)
		self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
