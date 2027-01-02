import shutil
import subprocess
import unittest
from pathlib import Path


class TestCustomerDisplay(unittest.TestCase):
	@unittest.skipUnless(shutil.which("node"), "needs Node")
	def test_sale_on_the_customers_screen(self):
		result = subprocess.run(
			["node", str(Path(__file__).with_name("test_customer_display.js"))],
			capture_output=True,
			text=True,
		)
		self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
