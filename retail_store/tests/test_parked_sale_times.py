import os
import shutil
import subprocess
import unittest
from pathlib import Path
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import frappe


class TestParkedSaleTimes(unittest.TestCase):
	def test_december_utc_time_uses_frappe_system_timezone(self):
		from retail_store.pos import register

		def convert(stamp):
			self.assertIsNone(stamp.tzinfo)
			return (stamp - timedelta(hours=7)).replace(tzinfo=timezone(timedelta(hours=-7)))

		with patch.object(register, "require_till"), \
			 patch.object(frappe.utils, "convert_utc_to_system_timezone", side_effect=convert, create=True) as mocked:
			result = register.get_register_parked_times([
				"2026-12-30T01:51:00.000Z",
				"2026-12-29T18:51:00-07:00",
				"2026-12-30 01:51:00",
			])
		self.assertEqual(set(result.values()), {"2026-12-29 18:51:00"})
		self.assertEqual(len(result), 3)
		self.assertEqual(mocked.call_count, 3)
		mocked.assert_any_call(datetime(2026, 12, 30, 1, 51))

	def test_december_time_matches_system_timezone(self):
		from zoneinfo import ZoneInfo
		from retail_store.pos import register

		def convert(stamp):
			return stamp.replace(tzinfo=timezone.utc).astimezone(ZoneInfo("America/Edmonton"))

		with patch.object(register, "require_till"), \
			 patch.object(frappe.utils, "convert_utc_to_system_timezone", side_effect=convert, create=True):
			result = register.get_register_parked_times(["2025-12-30T01:51:00Z"])
		self.assertEqual(result["2025-12-30T01:51:00Z"], "2025-12-29 18:51:00")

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
