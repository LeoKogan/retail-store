"""Offline tests for choosing a register when a person may use several."""

import ast
import unittest
from pathlib import Path
from types import SimpleNamespace

SOURCE = Path(__file__).resolve().parents[1] / "pos" / "register.py"


class Row(dict):
	__getattr__ = dict.get


class TestChooseRegister(unittest.TestCase):
	def setUp(self):
		self.openings = []
		self.default = None

		def get_value(doctype, filters, fields, **kwargs):
			if doctype == "POS Profile User":
				return self.default
			for row in self.openings:
				if all(row.get(k) == v for k, v in filters.items() if k in ("user", "pos_profile")):
					return row[fields] if isinstance(fields, str) else row
			return None

		tree = ast.parse(SOURCE.read_text())
		wanted = {"_open_shift", "_preferred_profile", "_choose_register"}
		tree.body = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in wanted]
		scope = {
			"frappe": SimpleNamespace(
				session=SimpleNamespace(user="ben"), db=SimpleNamespace(get_value=get_value)
			),
			"list_pos_profiles": lambda: self.profiles,
		}
		exec(compile("from __future__ import annotations\n" + ast.unparse(tree), str(SOURCE), "exec"), scope)
		self._choose = scope["_choose_register"]
		self.profiles = ["Till 1", "Till 2"]

	def choose(self, *args):
		shift, profile, ask = self._choose(self.profiles, *args)
		return shift and shift.name, profile, ask

	def open(self, name, profile, user):
		self.openings.append(Row(name=name, pos_profile=profile, user=user))

	def test_one_register_never_asks(self):
		self.profiles = ["Till 1"]
		self.assertEqual(self.choose(), (None, "Till 1", False))
		self.open("O1", "Till 1", "anna")
		self.assertEqual(self.choose(), ("O1", "Till 1", False))

	def test_several_registers_ask_even_with_a_default_or_a_colleagues_open_one(self):
		self.default = "Till 1"
		self.assertEqual(self.choose(), (None, None, True))
		self.open("O1", "Till 1", "anna")
		self.assertEqual(self.choose(), (None, None, True))

	def test_second_register_can_be_opened_beside_a_colleagues(self):
		self.open("O1", "Till 1", "anna")
		self.assertEqual(self.choose("Till 2"), (None, "Till 2", False))
		self.assertEqual(self.choose("Till 1"), ("O1", "Till 1", False))

	def test_own_open_register_wins(self):
		self.open("O1", "Till 1", "anna")
		self.open("O2", "Till 2", "ben")
		self.assertEqual(self.choose("Till 1", "O1"), ("O2", "Till 2", False))

	def test_choice_ends_with_its_opening(self):
		self.open("O1", "Till 1", "anna")
		self.assertEqual(self.choose("Till 1", "O1"), ("O1", "Till 1", False))
		self.openings.clear()
		self.assertEqual(self.choose("Till 1", "O1"), (None, None, True))
		self.open("O3", "Till 1", "anna")
		self.assertEqual(self.choose("Till 1", "O1"), (None, None, True))

	def test_register_the_person_may_not_use_is_ignored(self):
		self.open("O9", "Till 9", "anna")
		self.assertEqual(self.choose("Till 9", "O9"), (None, None, True))


if __name__ == "__main__":
	unittest.main()
