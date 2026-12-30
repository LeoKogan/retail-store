"""Bills and coins the cashier counts when opening and closing the register.

Pure Python (no frappe import) so the arithmetic can be unit tested without a
site. Amounts are worked out in cents to avoid float drift ($0.05 x 7, etc.).

Canada has had no penny since 2013, so the smallest coin is the nickel.
"""

from __future__ import annotations

# key: what the browser sends back; value_cents: face value.
CAD_DENOMINATIONS = (
	{"key": "100", "label": "$100", "value_cents": 10000, "kind": "bill"},
	{"key": "50", "label": "$50", "value_cents": 5000, "kind": "bill"},
	{"key": "20", "label": "$20", "value_cents": 2000, "kind": "bill"},
	{"key": "10", "label": "$10", "value_cents": 1000, "kind": "bill"},
	{"key": "5", "label": "$5", "value_cents": 500, "kind": "bill"},
	{"key": "2", "label": "$2", "value_cents": 200, "kind": "coin"},
	{"key": "1", "label": "$1", "value_cents": 100, "kind": "coin"},
	{"key": "0.25", "label": "25¢", "value_cents": 25, "kind": "coin"},
	{"key": "0.10", "label": "10¢", "value_cents": 10, "kind": "coin"},
	{"key": "0.05", "label": "5¢", "value_cents": 5, "kind": "coin"},
)

# Highest count accepted for one denomination: catches a barcode scanned
# into a count box by mistake.
MAX_COUNT = 10000


class CountError(ValueError):
	"""The browser sent a count the server will not accept."""


def denominations_for_client():
	return [
		{
			"key": d["key"],
			"label": d["label"],
			"value": d["value_cents"] / 100,
			"kind": d["kind"],
		}
		for d in CAD_DENOMINATIONS
	]


def parse_counts(counts: dict | None) -> list[dict]:
	"""Turn {"20": 3, "0.25": 8} into ordered count lines.

	Every denomination comes back, with count 0 where none was given, so the
	saved record always shows the full drawer. Unknown keys, negatives,
	fractions and silly numbers are refused rather than ignored.
	"""
	counts = counts or {}
	if not isinstance(counts, dict):
		raise CountError("Counts must be a mapping of denomination to number.")

	known = {d["key"] for d in CAD_DENOMINATIONS}
	unknown = sorted(set(counts) - known)
	if unknown:
		raise CountError("Unknown denomination: " + ", ".join(unknown))

	lines = []
	for d in CAD_DENOMINATIONS:
		raw = counts.get(d["key"], 0)
		if raw in (None, ""):
			raw = 0
		try:
			number = float(raw)
		except (TypeError, ValueError):
			raise CountError(f"Count for {d['label']} is not a number.") from None
		if number != int(number):
			raise CountError(f"Count for {d['label']} must be a whole number.")
		count = int(number)
		if count < 0:
			raise CountError(f"Count for {d['label']} cannot be negative.")
		if count > MAX_COUNT:
			raise CountError(f"Count for {d['label']} looks wrong ({count}).")
		lines.append(
			{
				"key": d["key"],
				"label": d["label"],
				"value_cents": d["value_cents"],
				"count": count,
				"amount_cents": d["value_cents"] * count,
			}
		)
	return lines


def total_cents(lines: list[dict]) -> int:
	return sum(line["amount_cents"] for line in lines)


def to_amount(cents: int) -> float:
	return round(cents / 100, 2)
