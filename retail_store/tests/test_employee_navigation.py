"""Offline tests: store employees do not see Manufacturing, Projects, Assets or Quality."""

import copy
import importlib
import sys
import types
import unittest
from unittest import mock


class Boot(dict):
	def __getattr__(self, key):
		return self.get(key)

	def __setattr__(self, key, value):
		self[key] = value


def make_boot():
	rows = [
		{"link_type": "Sidebar", "link_to": name, "hidden": 0}
		for name in [
			"Setup",
			"Accounts",
			"Selling",
			"Buying",
			"Stock",
			"Manufacturing",
			"Projects",
			"Assets",
			"Quality",
		]
	]
	return Boot(
		dock={
			"erpnext": rows,
			"hrms": [{"link_type": "Sidebar", "link_to": "Leaves", "hidden": 0}],
		},
		app_data=[
			{"app_name": "erpnext", "dock": copy.deepcopy(rows)},
			{"app_name": "raven", "dock": [{"link_type": "Sidebar", "link_to": "Raven"}]},
			{"app_name": "retail_store", "dock": []},
		],
		module_sidebars={
			"Manufacturing": {"module": "Manufacturing"},
			"Projects": {"module": "Projects"},
			"Assets": {"module": "Assets"},
			"Quality": {"module": "Quality Management"},
			"Selling": {"module": "Selling"},
			"Raven": {"module": "Raven"},
			"Shift & Attendance": {
				"module": "Shift & Attendance",
				"items": [{"link_type": "DocType", "link_to": "Timesheet"}],
			},
		},
		desktop_icons=[
			{"label": "ERPNext", "icon_type": "App", "link_type": None, "link_to": None},
			{"label": "Stock", "icon_type": "Link", "link_type": "Workspace Sidebar", "link_to": "Stock"},
			{
				"label": "Quality",
				"icon_type": "Link",
				"link_type": "Workspace Sidebar",
				"link_to": "Quality",
			},
			{
				"label": "Staff Portal",
				"icon_type": "Link",
				"link_type": "External",
				"link_to": None,
				"link": "/staff",
			},
		],
	)


class EmployeeNavigationTest(unittest.TestCase):
	def setUp(self):
		self.frappe = types.ModuleType("frappe")
		self.frappe.session = types.SimpleNamespace(user="store.associate@example.com")
		self.roles = ["Store Associate", "Employee", "All", "Guest", "Desk User"]
		self.frappe.get_roles = lambda user=None: self.roles
		patcher = mock.patch.dict(sys.modules, {"frappe": self.frappe})
		patcher.start()
		self.addCleanup(patcher.stop)
		sys.modules.pop("retail_store.employee_navigation", None)
		self.addCleanup(sys.modules.pop, "retail_store.employee_navigation", None)
		self.nav = importlib.import_module("retail_store.employee_navigation")

	def test_store_employees_lose_only_the_four_entries(self):
		for role in ("Store Associate", "Sales Associate"):
			with self.subTest(role=role):
				self.roles = [role, "Employee"]
				boot = make_boot()
				original = copy.deepcopy(boot)
				self.nav.extend_bootinfo(boot)
				expected = ["Setup", "Accounts", "Selling", "Buying", "Stock"]
				self.assertEqual([r["link_to"] for r in boot.dock["erpnext"]], expected)
				self.assertEqual([r["link_to"] for r in boot.app_data[0]["dock"]], expected)
				self.assertEqual(boot.dock["hrms"], original.dock["hrms"])
				self.assertEqual(boot.app_data[1:], original.app_data[1:])
				self.assertEqual(boot.module_sidebars, original.module_sidebars)
				self.assertEqual(
					[i["label"] for i in boot.desktop_icons],
					["ERPNext", "Stock", "Staff Portal"],
				)

	def test_managers_and_admins_keep_everything(self):
		for role in ("Store Manager", "Sales Store Manager", "System Manager"):
			with self.subTest(role=role):
				self.roles = ["Store Associate", "Sales Associate", "Employee", role]
				boot = make_boot()
				self.nav.extend_bootinfo(boot)
				self.assertEqual(boot, make_boot())

		self.frappe.session.user = "Administrator"
		boot = make_boot()
		self.nav.extend_bootinfo(boot)
		self.assertEqual(boot, make_boot())

	def test_other_users_are_unchanged(self):
		self.roles = ["Employee", "Manufacturing User"]
		boot = make_boot()
		self.nav.extend_bootinfo(boot)
		self.assertEqual(boot, make_boot())

		self.frappe.session.user = "Guest"
		boot = make_boot()
		self.nav.extend_bootinfo(boot)
		self.assertEqual(boot, make_boot())

	def test_shared_cached_data_is_not_mutated(self):
		boot = make_boot()
		dock = boot.dock["erpnext"]
		app = boot.app_data[0]
		icons = boot.desktop_icons
		self.nav.extend_bootinfo(boot)
		self.assertEqual(len(dock), 9)
		self.assertEqual(len(app["dock"]), 9)
		self.assertEqual(len(icons), 4)
		once = copy.deepcopy(boot)
		self.nav.extend_bootinfo(boot)
		self.assertEqual(boot, once)

	def test_earlier_v16_sidebars_and_workspace_pins(self):
		boot = make_boot()
		boot.workspace_sidebar_item = {
			"manufacturing": {"module": "Manufacturing", "app": "erpnext"},
			"quality": {"module": "Quality Management", "app": "erpnext"},
			"selling": {"module": "Selling", "app": "erpnext"},
			"raven": {"module": "Raven", "app": "raven"},
		}
		boot.app_data[0]["workspaces"] = ["Home", "Assets", "Selling"]
		boot.dock["erpnext"].append({"link_type": "Workspace", "link_to": "Assets"})
		boot.dock["erpnext"].append({"link_type": "URL", "url": "/staff"})
		self.nav.extend_bootinfo(boot)
		self.assertEqual(list(boot.workspace_sidebar_item), ["selling", "raven"])
		self.assertEqual(boot.app_data[0]["workspaces"], ["Home", "Selling"])
		self.assertEqual(
			boot.dock["erpnext"][-1], {"link_type": "URL", "url": "/staff"}
		)
		self.assertEqual(len(boot.dock["erpnext"]), 6)

	def test_empty_boot(self):
		boot = Boot()
		self.nav.extend_bootinfo(boot)
		self.assertTrue(boot.retail_store_hidden_navigation)


if __name__ == "__main__":
	unittest.main()
