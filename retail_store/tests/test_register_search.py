import shutil
import subprocess
import unittest
from pathlib import Path


class TestRegisterSearch(unittest.TestCase):
	@unittest.skipUnless(shutil.which("node"), "needs Node")
	def test_browser_search(self):
		result = subprocess.run(
			["node", str(Path(__file__).with_name("test_register_search.js"))],
			capture_output=True,
			text=True,
		)
		self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
