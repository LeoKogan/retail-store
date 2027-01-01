"""Runtime logo resolution and print embedding."""

import base64
import importlib
import sys
import tempfile
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock


class TestBranding(unittest.TestCase):
	def setUp(self):
		p = mock.patch.dict(sys.modules)
		p.start()
		self.addCleanup(p.stop)
		initial = types.ModuleType("frappe")
		sys.modules.setdefault("frappe", initial)
		sys.modules.pop("retail_store.assets", None)
		import retail_store
		previous_assets = getattr(retail_store, "assets", None)

		def restore_assets():
			if previous_assets is None:
				if hasattr(retail_store, "assets"):
					delattr(retail_store, "assets")
			else:
				retail_store.assets = previous_assets

		self.addCleanup(restore_assets)
		from retail_store import assets

		temp = tempfile.TemporaryDirectory()
		self.addCleanup(temp.cleanup)
		self.root = Path(temp.name)
		self.company = {"CRAFTED": "/files/company.png"}
		self.settings = {"Navbar Settings": "/files/nav.png", "Website Settings": "/files/web.png"}
		self.content = {
			("public", "company.png"): b"company",
			("public", "nav.png"): b"nav",
			("public", "web.png"): b"web",
			("private", "private.png"): b"private",
		}
		for (kind, name), content in self.content.items():
			folder = self.root / kind / "files"
			folder.mkdir(parents=True, exist_ok=True)
			(folder / name).write_bytes(content)

		f = types.ModuleType("frappe")

		def get_value(dt, name, field):
			if dt == "Company":
				return self.company.get(name) if field == "company_logo" else name
			if dt == "POS Profile":
				return {"Register": "CRAFTED"}.get(name)
			return None

		f.db = SimpleNamespace(get_value=get_value, get_single_value=lambda dt, field: self.settings.get(dt))
		f.get_site_path = lambda *parts: str(self.root.joinpath(*parts))
		app = Path(assets.__file__).parent
		f.get_app_path = lambda name, *parts: str(app.joinpath(*parts))
		u = types.ModuleType("frappe.utils")
		u.get_url = lambda path=None: "https://shop.example.com" + (path or "")
		f.utils = u
		sys.modules["frappe"] = f
		sys.modules["frappe.utils"] = u
		sys.modules.pop("retail_store.branding", None)

		import retail_store
		original = getattr(retail_store, "branding", None)

		def restore():
			if original is None:
				if hasattr(retail_store, "branding"):
					delattr(retail_store, "branding")
			else:
				retail_store.branding = original

		self.addCleanup(restore)
		self.b = importlib.import_module("retail_store.branding")
		q = mock.patch.object(self.b, "retail_asset", side_effect=lambda path: "/assets/retail_store/" + path + "?v=test")
		q.start()
		self.addCleanup(q.stop)
		core = types.ModuleType("frappe.core.doctype.file.utils")
		core.find_file_by_url = lambda path: None
		sys.modules["frappe.core.doctype.file.utils"] = core

	def configure_logos(self):
		self.settings["Retail Store Settings"] = None
		logos = {
			"brand_logo": "/assets/retail_store/images/crafted_logo_full.svg",
			"brand_print_logo": "/assets/retail_store/images/crafted_logo_full.png",
		}
		self.b.frappe.db.get_single_value = lambda dt, field: (
			logos.get(field) if dt == "Retail Store Settings" else self.settings.get(dt)
		)

	def test_priority_and_pos_profile_company(self):
		b = self.b
		self.configure_logos()
		self.assertEqual(b.resolve_logo(pos_profile="Register"), "/files/company.png")
		self.company.clear()
		self.assertEqual(b.resolve_logo("CRAFTED"), "/files/nav.png")
		self.settings["Navbar Settings"] = " "
		self.assertEqual(b.resolve_logo("CRAFTED"), "/files/web.png")
		self.settings.clear()
		self.assertEqual(b.resolve_logo(), "/assets/retail_store/images/crafted_logo_full.svg?v=test")
		self.b.frappe.db.get_single_value = lambda dt, field: self.settings.get(dt)
		self.assertEqual(b.resolve_logo(), "")
		self.assertEqual(b.resolve_logo(for_print=True), "")

	def test_print_embeds_local_and_bundled_logos(self):
		b = self.b
		self.configure_logos()
		decode = lambda value: base64.b64decode(value.split(",", 1)[1])
		self.assertEqual(decode(b.resolve_logo("CRAFTED", for_print=True)), b"company")
		self.company["CRAFTED"] = "/private/files/private.png"
		self.assertEqual(decode(b.resolve_logo("CRAFTED", for_print=True)), b"private")
		self.company.clear()
		self.settings.clear()
		result = b.resolve_logo(for_print=True)
		self.assertTrue(result.startswith("data:image/png;base64,"))
		self.assertTrue(decode(result).startswith(b"\x89PNG"))

	def test_print_external_and_missing_logos(self):
		self.company["CRAFTED"] = "https://cdn.example.com/logo.png"
		self.assertEqual(self.b.resolve_logo("CRAFTED", for_print=True), "https://cdn.example.com/logo.png")
		self.company["CRAFTED"] = "/files/missing.png"
		self.assertEqual(self.b.resolve_logo("CRAFTED", for_print=True), "https://shop.example.com/files/missing.png")
		self.assertIsNone(self.b._local_logo("/files/../../private/files/private.png"))
