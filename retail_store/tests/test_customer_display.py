import shutil
import subprocess
import unittest
from pathlib import Path


class TestCustomerDisplay(unittest.TestCase):
	def test_sale_on_the_customers_screen(self):
		self.run_script("test_customer_display.js")

	def test_customers_add_themselves(self):
		self.run_script("test_customer_join.js")

	def test_no_website_menu_or_footer(self):
		html = (Path(__file__).parents[1] / "www" / "register-display.html").read_text()
		for block in ("banner", "navbar", "footer"):
			self.assertIn("{% block " + block + " %}{% endblock %}", html)

	def run_script(self, name):
		if not shutil.which("node"):
			self.skipTest("needs Node")
		result = subprocess.run(
			["node", str(Path(__file__).with_name(name))],
			capture_output=True,
			text=True,
		)
		self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
