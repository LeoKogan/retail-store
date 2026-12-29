"""Canadian cash denominations for the web register Open / Close page.

Includes the penny because the owner's Close register table lists $0.01.
The desk POS count still uses retail_store.pos.denominations (no penny).
"""

WEB_DENOMINATIONS = (
	{"key": "0.01", "label": "$0.01", "value": 0.01, "kind": "coin"},
	{"key": "0.05", "label": "$0.05", "value": 0.05, "kind": "coin"},
	{"key": "0.10", "label": "$0.10", "value": 0.10, "kind": "coin"},
	{"key": "0.25", "label": "$0.25", "value": 0.25, "kind": "coin"},
	{"key": "1", "label": "$1.00", "value": 1.00, "kind": "coin"},
	{"key": "2", "label": "$2.00", "value": 2.00, "kind": "coin"},
	{"key": "5", "label": "$5", "value": 5.00, "kind": "bill"},
	{"key": "10", "label": "$10", "value": 10.00, "kind": "bill"},
	{"key": "20", "label": "$20", "value": 20.00, "kind": "bill"},
	{"key": "50", "label": "$50", "value": 50.00, "kind": "bill"},
	{"key": "100", "label": "$100", "value": 100.00, "kind": "bill"},
)


def web_denominations():
	return [dict(row) for row in WEB_DENOMINATIONS]


def total_from_counts(counts: dict | None) -> float:
	counts = counts or {}
	total = 0.0
	by_key = {d["key"]: d["value"] for d in WEB_DENOMINATIONS}
	for key, qty in counts.items():
		if key not in by_key:
			continue
		total += by_key[key] * int(float(qty or 0))
	return round(total, 2)
