"""Hide expected drawer cash from employees when Blind Cash Count is enabled."""

import frappe

SETTINGS = "Retail Store Settings"
FIELD = "blind_cash_count"


def is_blind() -> bool:
	user = frappe.session.user
	if user == "Administrator":
		return False
	if {"Store Manager", "System Manager"}.intersection(frappe.get_roles(user)):
		return False
	# Frappe stores no Single default until a save or patch. Unset means ON.
	rows = frappe.db.sql(
		"select value from `tabSingles` where doctype=%s and field=%s",
		(SETTINGS, FIELD),
	)
	if not rows or rows[0][0] in (None, ""):
		return True
	return str(rows[0][0]) not in ("0", "False", "false")


def filter_preview(context: dict) -> dict:
	result = dict(context)
	result["blind_cash_count"] = True
	modes = []
	for mode in context.get("modes") or []:
		mode = dict(mode)
		if mode.get("is_cash"):
			for key in ("expected_amount", "counted_amount", "difference", "difference_type"):
				mode.pop(key, None)
		modes.append(mode)
	result["modes"] = modes
	for key in (
		"expected_total", "expected_help", "expected_cash", "cash_sales",
		"cash_movements", "returns_total", "exchanges_total",
	):
		result.pop(key, None)
	return result


def filter_cash_management(context: dict) -> dict:
	result = dict(context)
	result["blind_cash_count"] = True
	result.pop("net_movement", None)
	if "summary" in context:
		summary = context.get("summary") or {}
		result["summary"] = {"opening_float": summary["opening_float"]} if "opening_float" in summary else {}
	return result


def filter_closing(result: dict) -> dict:
	from retail_store.pos.cash import _is_drawer_cash

	filtered = {
		"pos_closing_entry": result["pos_closing_entry"],
		"status": result["status"],
		"currency": result["currency"],
		"blind_cash_count": True,
		"rows": [],
	}
	counted = 0.0
	for row in result.get("rows") or []:
		mode = row["mode_of_payment"]
		cash = bool(row.get("is_cash")) or _is_drawer_cash(
			mode, frappe.db.get_value("Mode of Payment", mode, "type")
		)
		item = {"mode_of_payment": mode, "is_cash": cash, "closing_amount": row["closing_amount"]}
		if cash:
			counted += float(row.get("closing_amount") or 0)
		else:
			item.update({k: row[k] for k in ("opening_amount", "expected_amount", "difference") if k in row})
		filtered["rows"].append(item)
	filtered["counted_cash"] = round(counted, 2)
	return filtered


def filter_slip(slip):
	if not slip or slip.get("kind") != "Closing":
		return slip
	result = dict(slip)
	result["blind_cash_count"] = True
	for key in ("expected", "difference", "difference_type", "cash_in", "cash_out"):
		result.pop(key, None)
	result["payments"] = [
		{
			"mode_of_payment": p["mode_of_payment"],
			"is_cash": p.get("is_cash", False),
			"counted": p["counted"],
		}
		for p in slip.get("payments") or []
	]
	return result
