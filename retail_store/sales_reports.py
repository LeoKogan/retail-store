"""Store sales emails that replace the old Hourly-Sales and HDM-Sales scripts.

* Hourly sales email: sales in the last hour and today, by store, against today's
  goal, with the payments by method, online sales and sales per hour by employee.
  On the last run of the day it adds the end-of-day cash section: cash for the
  market week (Wednesday to Sunday), the Monday deposit (Friday to Sunday cash)
  and each register's close with counted vs expected cash.
* Nightly employee report: the day's sales by payment method, the month so far,
  the consignor share of the month, sales by employee with hours, and a CSV of
  sales that need a look (cancelled, parked, or left as a draft).

Everything is read from ERPNext: Sales Invoice (is_pos), POS Invoice, payments,
Store Sales Targets, Store Sales By Employee, Store Timesheets, POS Opening and
Closing Entries, and Consignor Ledger Entry when the consignor app is installed.
Nothing is read from the External POS.

Both reports are off until they are turned on in Retail Store Settings. They go to
staff who subscribed on My Notifications and whose roles still allow it, by email or
as a short SMS, and by email to the shared mailboxes of the Staff Notification Type.
Times are America/Edmonton.
"""

import csv
import io
from collections import defaultdict
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

import frappe
from frappe import _
from frappe.utils import cint, flt, get_datetime, get_system_timezone

from retail_store.backfill import MARKER
from retail_store.goals import find_store_warehouse

STORE_ZONE = "America/Edmonton"
SETTINGS = "Retail Store Settings"
WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


# ---------------------------------------------------------------- time helpers


def store_now(now=None):
	"""The current time in Edmonton, as a naive datetime."""
	if now:
		return get_datetime(now)
	stamp = datetime.now(ZoneInfo(get_system_timezone() or STORE_ZONE))
	return stamp.astimezone(ZoneInfo(STORE_ZONE)).replace(tzinfo=None)


def parse_hours(text):
	"""'10-19' -> range(10, 20); '10, 12-14' -> [10, 12, 13, 14]. Bad parts are ignored."""
	hours = set()
	for part in str(text or "").replace(";", ",").split(","):
		part = part.strip()
		if not part:
			continue
		try:
			if "-" in part:
				start, end = (int(p) for p in part.split("-", 1))
				hours.update(h for h in range(start, end + 1) if 0 <= h <= 23)
			elif 0 <= int(part) <= 23:
				hours.add(int(part))
		except ValueError:
			continue
	return sorted(hours)


def hourly_hours_for(day, wed_sat, sun_tue):
	"""Hours the hourly email goes out: one list for Wednesday to Saturday, one for Sunday to Tuesday."""
	return parse_hours(wed_sat if day.weekday() in (2, 3, 4, 5) else sun_tue)


def is_last_hourly_of_day(now, wed_sat, sun_tue):
	hours = hourly_hours_for(now, wed_sat, sun_tue)
	return bool(hours) and now.hour == hours[-1]


def market_week_bounds(now, at_end_of_day):
	"""Market week is Wednesday to Sunday. On Monday and Tuesday, the week just finished.

	Returns (wednesday, sunday, start, end, complete)."""
	dow = now.weekday()  # Mon=0 ... Sun=6
	if dow in (0, 1):
		wednesday = now.date() - timedelta(days=dow + 5)
		complete = True
	else:
		wednesday = now.date() - timedelta(days=(dow - 2) % 7)
		# Sunday's last hourly treats the week as complete; otherwise it is "so far".
		complete = dow == 6 and at_end_of_day
	start = datetime.combine(wednesday, time(0, 0))
	end = datetime.combine(wednesday + timedelta(days=5), time(0, 0)) if complete else now
	return wednesday, wednesday + timedelta(days=4), start, end, complete


def money(amount):
	amount = flt(amount, 2)
	return ("-$" if amount < 0 else "$") + f"{abs(amount):,.2f}"


def format_posting_time(value):
	"""HH:MM:SS without a trailing dot from fractional seconds or a one-digit hour."""
	if value in (None, ""):
		return ""
	if isinstance(value, timedelta):
		seconds = int(value.total_seconds()) % 86400
		hours, rem = divmod(seconds, 3600)
		minutes, secs = divmod(rem, 60)
		return f"{hours:02d}:{minutes:02d}:{secs:02d}"
	if isinstance(value, time):
		return value.strftime("%H:%M:%S")
	if isinstance(value, datetime):
		return value.strftime("%H:%M:%S")
	text = str(value).strip()
	if "." in text:
		text = text.split(".", 1)[0]
	parts = text.split(":")
	if len(parts) >= 3:
		try:
			return f"{int(parts[0]):02d}:{int(parts[1]):02d}:{int(float(parts[2])):02d}"
		except ValueError:
			pass
	return text.rstrip(".")


# ---------------------------------------------------------------- settings


def get_settings():
	return frappe.get_cached_doc(SETTINGS)


def setting(settings, field, default=None):
	value = settings.get(field)
	return default if value in (None, "") else value


# ---------------------------------------------------------------- sales data


def _invoice_rows(doctype, from_date, to_date):
	from retail_store.pos.gift_card_sales import take_gift_cards_off

	invoice = frappe.qb.DocType(doctype)
	original = frappe.qb.DocType(doctype).as_("original")
	item = frappe.qb.DocType(f"{doctype} Item")
	profile = frappe.qb.DocType("POS Profile")
	query = (
		frappe.qb.from_(invoice)
		.left_join(original)
		.on(original.name == invoice.return_against)
		.left_join(item)
		.on((item.parent == invoice.name) & (item.idx == 1))
		.left_join(profile)
		.on(profile.name == invoice.pos_profile)
		.select(
			invoice.name,
			invoice.is_pos,
			invoice.posting_date,
			invoice.posting_time,
			invoice.base_net_total,
			invoice.base_grand_total,
			invoice.change_amount,
			invoice.set_warehouse,
			invoice.owner,
			invoice.is_return,
			original.owner.as_("sold_by"),
			item.warehouse.as_("item_warehouse"),
			profile.warehouse,
		)
		.where(invoice.docstatus == 1)
		.where(invoice.posting_date >= from_date)
		.where(invoice.posting_date <= to_date)
	)
	if doctype == "Sales Invoice":
		# These repeat POS Invoices that are already counted.
		query = query.where(invoice.is_consolidated == 0)
		query = query.where(invoice.is_opening != "Yes")
		query = query.select(invoice[MARKER].as_("backfilled"))
	else:
		query = query.where(invoice.is_pos == 1)
	rows = []
	for row in take_gift_cards_off(query.run(as_dict=True), doctype):
		data = dict(row)
		data["doctype"] = doctype
		rows.append(frappe._dict(data))
	return rows


def get_sales(from_date, to_date):
	"""Submitted sales in the date range, with store, seller, time and payments."""
	rows = _invoice_rows("Sales Invoice", from_date, to_date) + _invoice_rows("POS Invoice", from_date, to_date)
	outlets = frappe.get_all(
		"Store Outlets", filters={"warehouse": ["is", "set"]}, fields=["name", "warehouse", "outlet_name"]
	)
	outlet_by_warehouse = {o.warehouse: o for o in outlets}
	employees = {
		e.user_id: e
		for e in frappe.get_all(
			"Employee", filters={"user_id": ["is", "set"]}, fields=["name", "user_id", "employee_name", "preferred_name"]
		)
	}
	payments = defaultdict(list)
	for doctype in ("Sales Invoice", "POS Invoice"):
		names = [r["name"] for r in rows if r["doctype"] == doctype]
		if not names:
			continue
		for pay in frappe.get_all(
			"Sales Invoice Payment",
			filters={"parent": ["in", names], "parenttype": doctype},
			fields=["parent", "mode_of_payment", "amount"],
			limit_page_length=0,
		):
			payments[(doctype, pay.parent)].append(pay)
	mode_types = {m.name: m.type for m in frappe.get_all("Mode of Payment", fields=["name", "type"])}

	sales = []
	for row in rows:
		stamp = get_datetime(f"{row['posting_date']} {row['posting_time'] or '00:00:00'}")
		outlet = outlet_by_warehouse.get(find_store_warehouse(row, outlet_by_warehouse))
		seller = None if row.get("backfilled") else employees.get(row.get("sold_by") or row["owner"])
		sale_payments = [
			frappe._dict(
				mode=p.mode_of_payment,
				amount=flt(p.amount),
				kind=payment_kind(p.mode_of_payment, mode_types.get(p.mode_of_payment)),
			)
			for p in payments.get((row["doctype"], row["name"]), [])
		]
		deduct_change(sale_payments, row.get("change_amount"))
		sales.append(
			frappe._dict(
				name=row["name"],
				stamp=stamp,
				date=stamp.date(),
				store=bool(cint(row["is_pos"]) or outlet),
				outlet=outlet.name if outlet else None,
				outlet_label=(outlet.outlet_name or outlet.name) if outlet else None,
				employee=seller.name if seller else None,
				employee_label=(seller.preferred_name or seller.employee_name or seller.name) if seller else None,
				net=flt(row["base_net_total"]),
				grand=flt(row["base_grand_total"]),
				change_amount=flt(row.get("change_amount")),
				payments=sale_payments,
			)
		)
	return sales


def deduct_change(payments, change_amount):
	"""Take the invoice change off the cash tender, as POS Closing Entry does."""
	change = flt(change_amount)
	if not change:
		return payments
	cash_rows = [p for p in payments if p.kind == "cash"]
	if cash_rows:
		cash_rows[0].amount = flt(cash_rows[0].amount) - change
	return payments


def payment_kind(mode, mode_type):
	name = (mode or "").lower()
	if "gift" in name:
		return "gift"
	if "loyalty" in name:
		return "loyalty"
	if "store credit" in name:
		return "store_credit"
	if mode_type == "Cash" and "rounding" not in name:
		return "cash"
	if mode_type in ("Bank", "Phone") or any(word in name for word in ("card", "helcim", "debit", "credit", "visa")):
		return "card"
	return "other"


PAYMENT_LABELS = (
	("cash", "Cash"),
	("card", "Card"),
	("gift", "Gift Card"),
	("store_credit", "Store Credit"),
	("loyalty", "Loyalty"),
	("other", "Other"),
)


def payments_by_kind(sales):
	totals = defaultdict(float)
	for sale in sales:
		for pay in sale.payments:
			totals[pay.kind] += pay.amount
	return {kind: flt(amount, 2) for kind, amount in totals.items()}


def cash_of(sale):
	"""Cash kept from the sale. get_sales already takes change off the cash tender."""
	return sum(p.amount for p in sale.payments if p.kind == "cash")


# ---------------------------------------------------------------- hourly email


def build_hourly_report(now, sales, targets, sales_per_hour=()):
	"""Plain-text hourly report. sales covers today; targets is {outlet: goal}."""
	today = now.date()
	hour_ago = now - timedelta(hours=1)
	store_sales = [s for s in sales if s.store and s.date == today]
	online_sales = [s for s in sales if not s.store and s.date == today]
	day_total = sum(s.net for s in store_sales)
	hour_total = sum(s.net for s in store_sales if s.stamp >= hour_ago)
	online_day = sum(s.net for s in online_sales)
	goal = sum(flt(v) for v in targets.values())

	lines = ["Total", f"Hour {money(hour_total)}", f"Day {money(day_total)}"]
	lines.append(goal_line(day_total, goal))

	by_outlet = defaultdict(list)
	for sale in store_sales:
		by_outlet[sale.outlet].append(sale)
	labels = {s.outlet: s.outlet_label for s in store_sales}
	for outlet in sorted(set(by_outlet) | {o for o, v in targets.items() if flt(v)}, key=lambda o: labels.get(o) or o or ""):
		rows = by_outlet.get(outlet, [])
		if not rows and not flt(targets.get(outlet)):
			continue
		daily = sum(s.net for s in rows)
		hourly = sum(s.net for s in rows if s.stamp >= hour_ago)
		lines += ["", f"|{labels.get(outlet) or outlet}|"]
		if hourly:
			lines.append(f"Hourly {money(hourly)}")
		lines.append(f"Daily {money(daily)}")
		lines.append(goal_line(daily, flt(targets.get(outlet))))
		kinds = payments_by_kind(rows)
		for kind, label in PAYMENT_LABELS:
			if kinds.get(kind):
				lines.append(f"{label}: {money(kinds[kind])}")

	lines += ["", f"Online and other sales: {money(online_day)} (not counted toward store goals)"]

	if sales_per_hour:
		lines += ["", "Sales/Hr:"]
		for rank, row in enumerate(sales_per_hour, 1):
			lines.append(f"{rank}. {row['name']} {money(row['per_hour']).split('.')[0]}/h ({round(row['hours'])}h)")
	return "\n".join(lines), bool(store_sales or online_sales)


def goal_line(actual, goal):
	if not goal:
		return "no goal set"
	if goal > actual:
		return "to go " + money(goal - actual)
	return "Over \U0001F601 " + money(actual - goal)


def get_targets(day):
	return {
		row.outlet_name: flt(row.sales_target)
		for row in frappe.get_all(
			"Store Sales Targets", filters={"sales_target_date": day}, fields=["outlet_name", "sales_target"]
		)
	}


def get_sales_per_hour(day):
	"""Month-to-date sales per hour by employee, from Store Sales By Employee and Store Timesheets."""
	start = day.replace(day=1)
	sales = defaultdict(float)
	for row in frappe.get_all(
		"Store Sales By Employee",
		filters={"date": ["between", [start, day]]},
		fields=["employee", "sales"],
		limit_page_length=0,
	):
		sales[row.employee] += flt(row.sales)
	hours = defaultdict(float)
	sheets = frappe.get_all(
		"Store Timesheets", filters={"employee": ["in", list(sales) or [""]]}, fields=["name", "employee"]
	)
	employee_of = {s.name: s.employee for s in sheets}
	if sheets:
		for log in frappe.get_all(
			"Store Timesheets Detail",
			filters={"parent": ["in", list(employee_of)], "parenttype": "Store Timesheets"},
			fields=["parent", "from_time", "hours", "extra_hrs"],
			limit_page_length=0,
		):
			if log.from_time and start <= get_datetime(log.from_time).date() <= day:
				hours[employee_of[log.parent]] += flt(log.hours) + flt(log.extra_hrs)
	rows = []
	for employee, total in sales.items():
		if hours.get(employee, 0) <= 0:
			continue
		rows.append(
			{
				"employee": employee,
				"name": employee_name(employee),
				"sales": flt(total, 2),
				"hours": hours[employee],
				"per_hour": flt(total / hours[employee], 2),
			}
		)
	return sorted(rows, key=lambda r: r["per_hour"], reverse=True)


def employee_name(employee):
	row = frappe.db.get_value("Employee", employee, ["preferred_name", "employee_name"], as_dict=True) or {}
	return row.get("preferred_name") or row.get("employee_name") or employee


# ---------------------------------------------------------------- end-of-day cash


def build_eod_cash_section(now, week_sales, closures, open_registers, threshold=1):
	wednesday, sunday, _start, _end, complete = market_week_bounds(now, at_end_of_day=True)
	so_far = "" if complete else " so far"
	labels = {}
	week_cash = defaultdict(float)
	deposit = defaultdict(lambda: defaultdict(float))
	for sale in week_sales:
		if not sale.store or not sale.outlet:
			continue
		labels[sale.outlet] = sale.outlet_label or sale.outlet
		cash = cash_of(sale)
		week_cash[sale.outlet] += cash
		if sale.date.weekday() in (4, 5, 6):
			deposit[sale.outlet][sale.date] += cash

	lines = ["", "", "--- End of day cash ---"]
	lines.append(f"Market week Wed {wednesday:%d %b} - Sun {sunday:%d %b %Y}{so_far}")
	for outlet in sorted(week_cash, key=lambda o: labels[o]):
		lines.append(f"  {labels[outlet]}  {money(week_cash[outlet])}")
	lines.append(f"  Total      {money(sum(week_cash.values()))}")

	lines += ["", f"Monday deposit (Fri-Sun cash on sales){so_far}"]
	deposit_total = 0
	for outlet in sorted(set(week_cash) | set(deposit), key=lambda o: labels.get(o) or o):
		amount = sum(deposit[outlet].values())
		deposit_total += amount
		detail = " + ".join(
			f"{WEEKDAYS[day.weekday()]} {money(deposit[outlet][day])}" for day in sorted(deposit[outlet])
		)
		lines.append(f"  {labels.get(outlet) or outlet}  {money(amount)}" + (f"  ({detail})" if detail else ""))
	lines.append(f"  Total      {money(deposit_total)}")

	lines += ["", "Register close"]
	shown = 0
	for row in closures:
		shown += 1
		when = f" {row['closed_at']:%-I:%M %p}" if row.get("closed_at") else ""
		lines.append(f"  {row['register']}: closed{when}")
		lines.append("    " + cash_count_line(row.get("counted"), row.get("expected"), threshold))
	for row in open_registers:
		shown += 1
		lines.append(f"  {row['register']}: still open")
	if not shown:
		lines.append("  No register was opened today")
	return "\n".join(lines)


def cash_count_line(counted, expected, threshold=1):
	if counted is None or expected is None:
		return "Cash counted vs expected not recorded"
	diff = flt(counted, 2) - flt(expected, 2)
	text = f"Cash counted {money(counted)} vs expected {money(expected)}"
	if diff < 0:
		text += f", short {money(-diff)}"
	elif diff > 0:
		text += f", over {money(diff)}"
	else:
		text += ", even"
	if abs(diff) > flt(threshold):
		direction = "short" if diff < 0 else "over"
		text = (
			f"Cash counted {money(counted)} vs expected {money(expected)}. "
			f"Cash is {direction} by {money(abs(diff))} (more than the {money(threshold)} tolerance)."
		)
	return text


def get_register_closes(day):
	"""Submitted POS Closing Entries of the day, with the cash row of each."""
	start, end = datetime.combine(day, time(0)), datetime.combine(day + timedelta(days=1), time(0))
	closings = frappe.get_all(
		"POS Closing Entry",
		filters={"docstatus": 1, "period_end_date": ["between", [start, end]]},
		fields=["name", "pos_profile", "period_end_date", "pos_opening_entry"],
		order_by="period_end_date",
	)
	rows = []
	for closing in closings:
		counted = expected = None
		detail_doctype = frappe.get_meta("POS Closing Entry").get_field("payment_reconciliation").options
		for pay in frappe.get_all(
			detail_doctype,
			filters={"parent": closing.name},
			fields=["mode_of_payment", "expected_amount", "closing_amount"],
		):
			if payment_kind(pay.mode_of_payment, frappe.db.get_value("Mode of Payment", pay.mode_of_payment, "type")) == "cash":
				counted, expected = flt(pay.closing_amount), flt(pay.expected_amount)
				break
		rows.append(
			{
				"register": closing.pos_profile,
				"closed_at": get_datetime(closing.period_end_date) if closing.period_end_date else None,
				"counted": counted,
				"expected": expected,
				"opening": closing.pos_opening_entry,
			}
		)
	closed_openings = {r["opening"] for r in rows}
	open_registers = [
		{"register": o.pos_profile}
		for o in frappe.get_all(
			"POS Opening Entry",
			filters={"docstatus": 1, "status": "Open"},
			fields=["name", "pos_profile"],
		)
		if o.name not in closed_openings
	]
	return rows, open_registers


# ---------------------------------------------------------------- nightly report


def build_nightly_report(day, month_sales, employee_rows, consignor_share=None, unpaid=0):
	day_sales = [s for s in month_sales if s.date == day]
	kinds = payments_by_kind(day_sales)
	month_total = sum(s.net for s in month_sales)
	lines = ["Daily", f"Sales:\t{money(sum(s.net for s in day_sales))}"]
	for kind, label in PAYMENT_LABELS:
		lines.append(f"{label}:\t{money(kinds.get(kind, 0))}")
	lines += ["", "Monthly", "", f"Sales:\t{money(month_total)}"]
	if consignor_share is not None:
		pct = (consignor_share / month_total * 100) if month_total else 0
		lines.append(f"Consignors' share: {money(consignor_share)} | {pct:.2f}%")
	if unpaid:
		lines.append(f"Unpaid (on account): {money(unpaid)}")
	lines.append(f"Online and other sales:\t{money(sum(s.net for s in month_sales if not s.store))}")
	lines += ["", "Sales By User", f"{'Employee':<20}{'Sales':>12}{'Hours':>8}{'Sales/h':>10}{'Share':>8}"]
	for row in employee_rows:
		share = (row["sales"] / month_total * 100) if month_total else 0
		per_hour = f"{row['sales'] / row['hours']:.2f}" if row["hours"] else "-"
		lines.append(
			f"{row['name'][:20]:<20}{money(row['sales']):>12}{row['hours']:>8.1f}{per_hour:>10}{share:>7.1f}%"
		)
	return "\n".join(lines)


def month_employee_rows(day, month_sales):
	sales = defaultdict(float)
	names = {}
	for sale in month_sales:
		if sale.employee:
			sales[sale.employee] += sale.net
			names[sale.employee] = sale.employee_label
	hours = {row["employee"]: row["hours"] for row in get_sales_per_hour(day)}
	return sorted(
		(
			{"employee": e, "name": names[e] or e, "sales": flt(v, 2), "hours": flt(hours.get(e), 2)}
			for e, v in sales.items()
		),
		key=lambda r: r["sales"],
		reverse=True,
	)


def get_consignor_share(start, end):
	"""Consignors' share of sales in the period, from the consignor ledger. None without the consignor app."""
	if not frappe.db.exists("DocType", "Consignor Ledger Entry"):
		return None
	rows = frappe.get_all(
		"Consignor Ledger Entry",
		filters={"entry_type": ["in", ["Sale", "Sale Return"]], "posting_date": ["between", [start, end]]},
		fields=["entry_type", "amount"],
		limit_page_length=0,
	)
	# A sale credits the consignor (positive); a return takes it back.
	return flt(sum(abs(flt(r.amount)) * (-1 if r.entry_type == "Sale Return" else 1) for r in rows), 2)


def get_problem_sales(day):
	"""Cancelled till sales, parked sales and other till drafts of the day."""
	problems = []
	for doctype in ("Sales Invoice", "POS Invoice"):
		filters = {"is_pos": 1, "posting_date": day, "docstatus": ["in", [0, 2]]}
		fields = ["name", "docstatus", "posting_time", "grand_total", "owner", "pos_profile", "customer", "status"]
		if doctype == "Sales Invoice":
			fields.append("retail_parked")
			filters["is_consolidated"] = 0
		for row in frappe.get_all(doctype, filters=filters, fields=fields, limit_page_length=0):
			if row.docstatus == 2:
				problem = "Cancelled"
			elif row.get("retail_parked"):
				problem = "Parked, not completed"
			else:
				problem = "Draft, not completed"
			problems.append(
				{
					"invoice": row.name,
					"type": doctype,
					"problem": problem,
					"time": format_posting_time(row.posting_time),
					"total": flt(row.grand_total, 2),
					"register": row.pos_profile or "",
					"user": row.owner or "",
				}
			)
	return problems


def problem_sales_csv(problems):
	out = io.StringIO()
	writer = csv.DictWriter(out, fieldnames=["invoice", "type", "problem", "time", "total", "register", "user"])
	writer.writeheader()
	writer.writerows(problems)
	return out.getvalue()


# ---------------------------------------------------------------- scheduled jobs


def run_hourly():
	"""Scheduled every hour. Sends the hourly email and, at the nightly hour, the nightly report."""
	now = store_now()
	settings = get_settings()
	try:
		send_hourly_report(now, settings)
	except Exception:
		frappe.log_error(title="Hourly sales email failed", message=frappe.get_traceback())
	try:
		if cint(settings.get("nightly_report_enabled")) and now.hour == cint(setting(settings, "nightly_report_hour", 23)):
			send_nightly_report(now, settings)
	except Exception:
		frappe.log_error(title="Nightly employee report failed", message=frappe.get_traceback())


def render_hourly_report(now, settings=None, end_of_day=None):
	settings = settings or get_settings()
	wed_sat = setting(settings, "hourly_report_hours_wed_sat", "10-19")
	sun_tue = setting(settings, "hourly_report_hours_sun_tue", "10-17")
	if end_of_day is None:
		end_of_day = is_last_hourly_of_day(now, wed_sat, sun_tue)
	today = now.date()
	sales = get_sales(today, today)
	body, has_sales = build_hourly_report(now, sales, get_targets(today), get_sales_per_hour(today))
	if end_of_day:
		wednesday, _sunday, start, _end, _complete = market_week_bounds(now, at_end_of_day=True)
		week_sales = get_sales(wednesday, today)
		week_sales = [s for s in week_sales if s.stamp >= start]
		closures, open_registers = get_register_closes(today)
		body += build_eod_cash_section(
			now, week_sales, closures, open_registers, flt(setting(settings, "cash_difference_alert", 1))
		)
	return body, has_sales, end_of_day


def short_money(amount):
	amount = flt(amount, 2)
	return ("-$" if amount < 0 else "$") + f"{abs(amount):,.0f}"


def cash_difference_text(now, settings):
	"""One line listing today's closed registers whose cash differs by more than the alert amount."""
	threshold = flt(setting(settings, "cash_difference_alert", 1))
	closures, _open = get_register_closes(now.date())
	flagged = []
	for row in closures:
		if row.get("counted") is None or row.get("expected") is None:
			continue
		diff = flt(flt(row["counted"], 2) - flt(row["expected"], 2), 2)
		if abs(diff) > threshold:
			kind = "short" if diff < 0 else "over"
			flagged.append(f"{row['register']} {kind} {money(abs(diff))}")
	return "Cash difference: " + "; ".join(flagged) if flagged else ""


def report_prefix():
	from retail_store.site_branding import prefixed

	return prefixed("")


def build_hourly_text(now, sales, targets, cash_line=""):
	from retail_store.staff_notifications import join_text

	today = now.date()
	hour_ago = now - timedelta(hours=1)
	store_sales = [x for x in sales if x.store and x.date == today]
	day_total = sum(x.net for x in store_sales)
	hour_total = sum(x.net for x in store_sales if x.stamp >= hour_ago)
	goal = sum(flt(v) for v in targets.values())
	first = f"{report_prefix()}{now:%H:%M}: today {short_money(day_total)}"
	if goal:
		first += f" / goal {short_money(goal)} ({round(day_total / goal * 100)}%)"
	by_store = {}
	labels = {}
	for x in store_sales:
		key = x.outlet or "Other"
		by_store[key] = by_store.get(key, 0) + x.net
		labels[key] = x.outlet_label or key
	for outlet, target in targets.items():
		if flt(target) and outlet not in by_store:
			by_store[outlet] = 0
			labels[outlet] = frappe.db.get_value("Store Outlets", outlet, "outlet_name") or outlet
	stores = "; ".join(
		f"{labels[key]} {short_money(by_store[key])}"
		+ (f"/{short_money(targets[key])}" if flt(targets.get(key)) else "")
		for key in sorted(by_store, key=lambda k: labels[k])
	)
	online = sum(x.net for x in sales if not x.store and x.date == today)
	last = f"Last hour {short_money(hour_total)}"
	if online:
		last += f"; online today {short_money(online)}"
	return join_text([first, stores, last], cash_line)


def build_nightly_text(now, sales, cash_line=""):
	from retail_store.staff_notifications import join_text

	day = now.date()
	daily = sum(x.net for x in sales if x.date == day)
	monthly = sum(x.net for x in sales)
	return join_text([f"{report_prefix()}{day:%b} {day.day}: day {money(daily)}", f"{day:%b} to date {money(monthly)}"], cash_line)


def render_hourly_text(now, settings=None):
	settings = settings or get_settings()
	today = now.date()
	sales = get_sales(today, today)
	wed_sat = setting(settings, "hourly_report_hours_wed_sat", "10-19")
	sun_tue = setting(settings, "hourly_report_hours_sun_tue", "10-17")
	cash_line = cash_difference_text(now, settings) if is_last_hourly_of_day(now, wed_sat, sun_tue) else ""
	return build_hourly_text(now, sales, get_targets(today), cash_line)


def render_nightly_text(now, settings=None):
	settings = settings or get_settings()
	day = now.date()
	return build_nightly_text(now, get_sales(day.replace(day=1), day), cash_difference_text(now, settings))


def send_hourly_report(now, settings):
	from retail_store import staff_notifications as n

	if not cint(settings.get("hourly_report_enabled")):
		return False
	wed_sat = setting(settings, "hourly_report_hours_wed_sat", "10-19")
	sun_tue = setting(settings, "hourly_report_hours_sun_tue", "10-17")
	if now.hour not in hourly_hours_for(now, wed_sat, sun_tue):
		return False
	subscribers = n.get_subscribers(n.HOURLY, record_notes=True)
	if not n.has_subscribers(subscribers):
		return False
	body, has_sales, end_of_day = render_hourly_report(now, settings)
	if not (has_sales or end_of_day):
		return False
	return n.deliver(
		n.HOURLY,
		subscribers,
		lambda: {
			"subject": f"{report_prefix()}Daily Sales Report at {now:%H}",
			"message": "<pre>" + frappe.utils.escape_html(body) + "</pre>",
		},
		lambda: render_hourly_text(now, settings),
	)


def render_nightly_report(now):
	day = now.date()
	start = day.replace(day=1)
	sales = get_sales(start, day)
	unpaid = 0
	if sales:
		unpaid = flt(
			sum(
				flt(r.outstanding_amount)
				for r in frappe.get_all(
					"Sales Invoice",
					filters={"docstatus": 1, "is_pos": 1, "posting_date": ["between", [start, day]], "outstanding_amount": [">", 0]},
					fields=["outstanding_amount"],
				)
			),
			2,
		)
	body = build_nightly_report(
		day, sales, month_employee_rows(day, sales), get_consignor_share(start, day), unpaid
	)
	problems = get_problem_sales(day)
	if problems:
		body += f"\n\n{len(problems)} sale(s) to look at: see the attached CSV."
	return body, problems


def send_nightly_report(now, settings):
	from retail_store import staff_notifications as n

	subscribers = n.get_subscribers(n.NIGHTLY, record_notes=True)
	if not n.has_subscribers(subscribers):
		return False
	body, problems = render_nightly_report(now)
	attachments = []
	if problems:
		attachments.append({"fname": f"{now:%Y-%m-%d}-problem-sales.csv", "fcontent": problem_sales_csv(problems)})
	return n.deliver(
		n.NIGHTLY,
		subscribers,
		lambda: {
			"subject": f"{report_prefix()}Daily Sales Report",
			"message": "<pre>" + frappe.utils.escape_html(body) + "</pre>",
			"attachments": attachments,
		},
		lambda: render_nightly_text(now, settings),
	)


@frappe.whitelist()
def preview_hourly_report(end_of_day=0):
	"""The hourly email as it would look now, without sending it."""
	frappe.only_for(["System Manager", "Store Manager"])
	body, _has_sales, _eod = render_hourly_report(store_now(), end_of_day=True if cint(end_of_day) else None)
	return body


@frappe.whitelist()
def preview_nightly_report():
	"""The nightly report as it would look now, without sending it."""
	frappe.only_for(["System Manager", "Store Manager"])
	body, problems = render_nightly_report(store_now())
	return {"body": body, "problem_sales": problems}


def _text_preview(notification, message):
	from retail_store.staff_notifications import get_subscribers

	subscribers = get_subscribers(notification)
	return {
		"message": message,
		"length": len(message),
		"recipients": len(subscribers["SMS"]),
		"skipped": subscribers["missing"],
	}


@frappe.whitelist()
def preview_hourly_text():
	"""The hourly text message as it would look now, without sending it."""
	from retail_store.staff_notifications import HOURLY

	frappe.only_for(["System Manager", "Store Manager"])
	return _text_preview(HOURLY, render_hourly_text(store_now()))


@frappe.whitelist()
def preview_nightly_text():
	"""The nightly text message as it would look now, without sending it."""
	from retail_store.staff_notifications import NIGHTLY

	frappe.only_for(["System Manager", "Store Manager"])
	return _text_preview(NIGHTLY, render_nightly_text(store_now()))
