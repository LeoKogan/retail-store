"""Time off shown on the /clock page."""

from datetime import timedelta

import frappe
from frappe import _
from frappe.utils import getdate, today

from retail_store.staff import is_staff


def _date(value):
	return str(getdate(value)) if value else None


@frappe.whitelist(methods=["GET"])
def get_my_time_off():
	"""Return upcoming time off and the last 90 days for the signed-in employee only."""
	user = frappe.session.user
	if not user or user == "Guest":
		frappe.throw(_("Please log in to view your time off."), frappe.PermissionError)
	if not is_staff(user):
		frappe.throw(_("The staff portal is only available to staff."), frappe.PermissionError)

	# Never take the employee from request parameters.
	employees = frappe.get_all(
		"Employee",
		filters={"user_id": user, "status": "Active"},
		pluck="name",
		limit_page_length=2,
	)
	if len(employees) != 1:
		message = (
			_("More than one active employee record is linked to your account. Please contact your manager.")
			if employees
			else _("No active employee record is linked to your account. Please contact your manager.")
		)
		return {"has_employee": False, "message": message, "requests": []}

	cutoff = getdate(today()) - timedelta(days=90)
	# Associates use the web form to request time off. Read a fixed set of fields
	# for their own employee, including requests a manager entered for them.
	# This applies to managers and Administrator too: only their own requests.
	rows = frappe.get_all(
		"Leave Application",
		filters={"employee": employees[0], "to_date": [">=", cutoff]},
		fields=[
			"name",
			"from_date",
			"to_date",
			"leave_type",
			"half_day",
			"half_day_date",
			"total_leave_days",
			"status",
			"docstatus",
		],
		order_by="creation desc, name desc",
		limit_page_length=0,
	)
	return {
		"has_employee": True,
		"requests": [
			{
				"name": row.name,
				"from_date": _date(row.from_date),
				"to_date": _date(row.to_date),
				"leave_type": row.leave_type,
				"half_day": bool(row.half_day),
				"half_day_date": _date(row.half_day_date) if row.half_day else None,
				"total_leave_days": row.total_leave_days,
				"status": "Cancelled" if row.docstatus == 2 else (row.status or "Open"),
			}
			for row in rows
		],
	}
