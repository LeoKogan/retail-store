"""Utility functions for Retail Store app."""

import frappe


def get_retail_recipients():
	"""
	Get notification recipients for retail alerts.

	Priority:
	1. Global default retail_notification_email (comma-separated)
	2. Default Company's email
	3. Enabled HR/System Managers

	Returns:
		list: Email addresses to notify
	"""
	recipients = []

	# Check configured default
	configured = frappe.db.get_default("retail_notification_email")
	if configured:
		for addr in str(configured).split(","):
			addr = addr.strip()
			if addr:
				recipients.append(addr)

	if recipients:
		return recipients

	# Fall back to company email
	company = frappe.db.get_default("company")
	if not company:
		companies = frappe.get_all("Company", pluck="name", order_by="creation asc", limit=1)
		if companies:
			company = companies[0]

	if company:
		email = frappe.db.get_value("Company", company, "email")
		if email:
			return [email]

	# Fall back to HR/System Managers
	for role in ["HR Manager", "System Manager"]:
		users = frappe.get_all(
			"Has Role",
			filters={"role": role, "parenttype": "User"},
			pluck="parent",
		)
		if users:
			emails = frappe.get_all(
				"User",
				filters={"name": ["in", users], "enabled": 1, "user_type": "System User"},
				pluck="email",
			)
			recipients = [e for e in emails if e and "@" in e]
			if recipients:
				return recipients

	return []


def get_payroll_period(date):
	"""
	Get the Payroll Period for a given date.

	Args:
		date: Date to look up

	Returns:
		str: Payroll Period name or None
	"""
	periods = frappe.db.get_all(
		"Payroll Period",
		filters={"start_date": ["<=", date], "end_date": [">=", date]},
		pluck="name",
	)
	return periods[0] if periods else None


def format_time(dt):
	"""Format datetime as HH:MM."""
	if not dt:
		return ""
	s = str(dt)
	if " " in s:
		s = s.split(" ")[1]
	parts = s.split(":")
	if len(parts) >= 2:
		return f"{parts[0].zfill(2)}:{parts[1].zfill(2)}"
	return s


def get_employee_for_user(user=None):
	"""
	Get the Employee record for a user.

	Args:
		user: User ID (defaults to current user)

	Returns:
		str: Employee name or None
	"""
	if not user:
		user = frappe.session.user

	if not user or user == "Guest":
		return None

	employees = frappe.get_all(
		"Employee",
		filters={"user_id": user, "status": "Active"},
		pluck="name",
		limit=1,
	)
	return employees[0] if employees else None


def is_clocked_in(employee):
	"""
	Check if an employee is currently clocked in.

	Args:
		employee: Employee name

	Returns:
		bool: True if clocked in within last 16 hours
	"""
	if not employee:
		return False

	latest = frappe.get_all(
		"Employee Checkin",
		filters={"employee": employee},
		fields=["log_type", "time"],
		order_by="time desc, creation desc",
		limit=1,
	)

	if not latest or latest[0].log_type != "IN":
		return False

	age = frappe.utils.time_diff_in_seconds(
		frappe.utils.now_datetime(),
		latest[0].time
	)
	return age <= 16 * 3600  # 16 hours


def create_clock_entry(employee, log_type, time=None, device_id=None):
	"""
	Create an Employee Checkin entry.

	Args:
		employee: Employee name
		log_type: "IN" or "OUT"
		time: Datetime (defaults to now)
		device_id: Device identifier

	Returns:
		Document: The created Employee Checkin
	"""
	doc = frappe.get_doc({
		"doctype": "Employee Checkin",
		"employee": employee,
		"log_type": log_type,
		"time": time or frappe.utils.now_datetime(),
		"device_id": device_id,
	})
	doc.insert(ignore_permissions=True)
	return doc
