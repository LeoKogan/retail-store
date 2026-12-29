"""Guards for the v0.4 clean-up. Runs without a site:
python3 -m unittest retail_store.tests.test_fixture_cleanup
"""

import json
import os
import unittest

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def read(*parts):
	with open(os.path.join(APP, *parts), encoding="utf-8") as f:
		return f.read()


def fixture(name):
	return json.loads(read("fixtures", name))


class TestFixtureCleanup(unittest.TestCase):
	def test_cashier_close_is_gone_everywhere(self):
		for root, _dirs, files in os.walk(APP):
			if os.sep + "patches" in root or os.sep + "tests" in root:
				continue
			for f in files:
				if f.endswith((".json", ".py", ".html", ".js")):
					with self.subTest(file=os.path.join(root, f)):
						text = open(os.path.join(root, f), encoding="utf-8").read()
						self.assertNotIn("cashier-close", text)

	def test_old_doctypes_are_gone_everywhere(self):
		for root, _dirs, files in os.walk(APP):
			if os.sep + "patches" in root or os.sep + "tests" in root:
				continue
			for f in files:
				if f.endswith((".json", ".py", ".html", ".js")) and f != "old_addresses.js":
					with open(os.path.join(root, f), encoding="utf-8") as file:
						text = file.read()
					for old in ("Store Schedule", "store_schedule", "store-schedule", "Employee Info", "prefered_name", "Hard Target"):
						self.assertNotIn(old, text, os.path.join(root, f))

	def test_one_store_manager_role(self):
		roles = {r["name"] for r in fixture("role.json")}
		self.assertIn("Sales Store Manager", roles)
		self.assertNotIn("Store Sales Manager", roles)
		for root, _dirs, files in os.walk(APP):
			if os.sep + "patches" in root or os.sep + "tests" in root:
				continue
			for f in files:
				if f.endswith((".json", ".py", ".html")):
					text = open(os.path.join(root, f), encoding="utf-8").read()
					self.assertNotIn("Store Sales Manager", text, os.path.join(root, f))

	def test_discrepancy_notification_watches_register_cash_count(self):
		n = next(x for x in fixture("notification.json") if x["name"] == "Discrepancy on Register Closure")
		self.assertEqual(n["document_type"], "Register Cash Count")
		self.assertEqual(n["event"], "New")
		fields = {
			f["fieldname"]
			for f in json.loads(read("retail_store", "doctype", "register_cash_count", "register_cash_count.json"))["fields"]
		}
		for used in ("count_type", "difference", "pos_profile", "user", "counted_at", "mode_of_payment",
			"expected_amount", "counted_amount", "notes", "pos_closing_entry"):
			self.assertIn(used, fields)
			self.assertIn("doc." + used, n["condition"] + n["subject"] + n["message"])

	def test_scripts_have_one_copy(self):
		self.assertFalse(os.path.exists(os.path.join(APP, "retail_store", "automation", "server_scripts")))
		self.assertFalse(os.path.exists(os.path.join(APP, "retail_store", "web_page")))
		self.assertEqual(
			sorted(os.listdir(os.path.join(APP, "retail_store", "automation"))),
			["README.md"],
		)

	def test_patch_is_registered(self):
		self.assertIn("retail_store.patches.v0_4.remove_cashier_close_merge_store_roles", read("patches.txt"))


if __name__ == "__main__":
	unittest.main()
