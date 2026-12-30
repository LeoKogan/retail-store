import os
import shutil
import subprocess
import unittest
from pathlib import Path


class TestParkedSaleTimes(unittest.TestCase):
	def test_frontend_parked_time_and_discard(self):
		node = shutil.which("node")
		if not node:
			self.skipTest("Node.js is required for the frontend test")
		script = Path(__file__).with_name("test_parked_register.js")
		for zone in ("UTC", "America/Edmonton", "Asia/Tokyo"):
			result = subprocess.run(
				[node, str(script)], env=dict(os.environ, TZ=zone),
				capture_output=True, text=True, timeout=30,
			)
			self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
