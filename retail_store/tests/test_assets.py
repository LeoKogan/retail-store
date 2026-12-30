"""Website assets get a new URL whenever their content changes."""

import ast
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

try:
	import frappe
except ImportError as error:
	raise unittest.SkipTest("needs a bench") from error

APP = Path(__file__).resolve().parent.parent


class Context(dict):
	__getattr__ = dict.get
	__setattr__ = dict.__setitem__


class TestAssets(unittest.TestCase):
	def setUp(self):
		from retail_store import assets

		self.assets = assets
		self.temp = tempfile.TemporaryDirectory()
		self.addCleanup(self.temp.cleanup)
		self.base = Path(self.temp.name)
		self.public = self.base / "public"
		for folder in ("css", "js"):
			(self.public / folder).mkdir(parents=True)
		for file in list((APP / "public" / "css").iterdir()) + list((APP / "public" / "js").iterdir()):
			(self.public / file.parent.name / file.name).write_bytes(file.read_bytes())

		import shutil

		shutil.copytree(APP / "public" / "fonts", self.public / "fonts")

		def app_path(app, *parts):
			self.assertEqual(app, "retail_store")
			return str(self.base.joinpath(*parts))

		p = patch.object(frappe, "get_app_path", side_effect=app_path, create=True)
		p.start()
		self.addCleanup(p.stop)
		assets._cache.clear()
		self.addCleanup(assets._cache.clear)

	def test_hash_changes_only_with_content_and_is_cached(self):
		file = self.public / "js" / "web_register.js"
		first = self.assets.retail_asset("js/web_register.js")
		self.assertRegex(first, r"^/assets/retail_store/js/web_register\.js\?v=[0-9a-f]{16}$")
		with patch.object(Path, "read_bytes", side_effect=AssertionError("cached")):
			self.assertEqual(first, self.assets.retail_asset(first))
		file.write_bytes(file.read_bytes() + b"\n// changed\n")
		second = self.assets.retail_asset("js/web_register.js")
		self.assertNotEqual(first, second)

	def test_pages_render_versioned_assets(self):
		try:
			import jinja2
		except ImportError:
			self.skipTest("needs jinja2")
		context = Context()
		context.csrf_token = "csrf"
		self.assets.set_asset_context(context)
		env = jinja2.Environment(autoescape=True, loader=jinja2.FileSystemLoader(str(APP.parent)))
		for name in ("register", "register-display", "catalog", "customers"):
			source = (APP / "www" / (name + ".html")).read_text()
			source = source.replace('{% extends "templates/web.html" %}', "")
			html = env.from_string(source).render(context)
			fonts = re.findall(r"url\('([^']+)'\)", html)
			for font in fonts:
				self.assertRegex(font, r"^/assets/retail_store/fonts/[^?]+\.ttf\?v=[0-9a-f]{16}$")
			links = re.findall(r'(?:href|src)="([^"]+)"', html)
			self.assertTrue(links, name)
			for link in links:
				self.assertRegex(link, r"^/assets/retail_store/(css|js)/[^?]+\?v=[0-9a-f]{16}$")

	def test_each_controller_sets_asset_context(self):
		for name in ("register", "register_display", "catalog", "customers", "staff"):
			source = (APP / "www" / (name + ".py")).read_text()
			self.assertIn("set_asset_context(context)", source, name)

	def test_website_includes_are_versioned_without_changing_cached_hooks(self):
		hooks = ast.parse((APP / "hooks.py").read_text())
		values = {}
		for node in hooks.body:
			if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name):
				name = node.targets[0].id
				if name in ("web_include_css", "web_include_js", "update_website_context"):
					values[name] = ast.literal_eval(node.value)
		self.assertIn("retail_store.menu.update_website_context", values["update_website_context"])
		self.assertIn("retail_store.assets.update_website_context", values["update_website_context"])
		other = ["/assets/other_app/js/other.js?v=3"]
		css = values["web_include_css"] + other
		before = list(css)
		result = self.assets.update_website_context(Context(web_include_css=css, web_include_js=values["web_include_js"]))
		self.assertEqual(css, before)
		self.assertEqual(result["web_include_css"][-1], other[0])
		for link in result["web_include_css"][:-1] + result["web_include_js"]:
			self.assertRegex(link, r"\?v=[0-9a-f]{16}$")
		self.assertIs(result["retail_asset"], self.assets.retail_asset)

	def test_no_hand_set_asset_versions_remain(self):
		files = [APP / "hooks.py"]
		for folder in ("www", "templates", "public"):
			files += [p for p in (APP / folder).rglob("*") if p.suffix in (".html", ".js", ".css", ".py")]
		for file in files:
			text = file.read_text(encoding="utf-8")
			self.assertIsNone(
				re.search(r"/assets/retail_store/[^\"'\s]*\.(?:js|css)\?v=(?!\{\{)", text),
				str(file),
			)

	def test_missing_file_falls_back_to_commit_then_app_version(self):
		assets = self.assets
		with patch.object(assets, "_fallback", None):
			with patch.object(assets.subprocess, "run", return_value=type("R", (), {"stdout": "abcdef1234567890\n"})()):
				self.assertTrue(assets.retail_asset("js/missing.js").endswith("?v=abcdef123456"))
		with patch.object(assets, "_fallback", None):
			with patch.object(assets.subprocess, "run", side_effect=OSError("no git")):
				from retail_store import __version__
				self.assertTrue(assets.retail_asset("js/missing.js").endswith("?v=" + __version__))
