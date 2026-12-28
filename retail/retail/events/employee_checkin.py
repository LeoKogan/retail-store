"""Employee Checkin events for Retail."""

import frappe


def after_insert(doc, method=None):
    """SMS employee cell_number on clock IN/OUT."""
    if not doc.employee:
        frappe.log_error("Clock SMS: missing employee on " + str(doc.name), "Employee Clock SMS")
        return

    # SMS is optional; a new site may not have an SMS gateway configured.
    if not frappe.db.get_single_value("SMS Settings", "sms_gateway_url"):
        return

    emp = frappe.get_doc("Employee", doc.employee)
    raw = (emp.cell_number or "").strip()
    digits = "".join(ch for ch in raw if ch.isdigit())
    if not digits:
        # Employees without a phone number simply do not receive an SMS.
        return
    if len(digits) == 10:
        digits = "1" + digits
    phone = "+" + digits

    log_type = (doc.log_type or "").upper()
    when = doc.time or frappe.utils.now_datetime()
    message = (
        "Hello {0},\n"
        "You successfully clocked {1} at {2}.\n"
        "— Retail time clock"
    ).format(emp.employee_name, log_type, when)

    try:
        from frappe.core.doctype.sms_settings.sms_settings import send_sms
        send_sms([phone], message)
    except Exception:
        frappe.log_error(frappe.get_traceback(), "Employee Clock SMS")
