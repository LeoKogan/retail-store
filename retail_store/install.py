"""Installation helpers for a fresh Retail site."""

import json
import os

import frappe


def _read(*parts):
    with open(frappe.get_app_path("retail_store", *parts), encoding="utf-8") as f:
        return json.load(f)


def ensure_roles():
    """Create missing roles without changing roles that already exist."""
    for role in _read("fixtures", "role.json"):
        if not frappe.db.exists("Role", role["name"]):
            frappe.get_doc(dict(role)).insert(ignore_permissions=True)


def before_install():
    ensure_roles()


def before_migrate():
    ensure_roles()


def ensure_scheduled_jobs():
    """Make sure every enabled scheduled Server Script has a scheduled job."""
    for record in _read("fixtures", "server_script.json"):
        if record.get("script_type") != "Scheduler Event":
            continue
        name = record["name"]
        if not frappe.db.exists("Server Script", name):
            continue
        doc = frappe.get_doc("Server Script", name)
        if frappe.db.exists("Scheduled Job Type", {"server_script": name}):
            continue
        frappe.get_doc(
            {
                "doctype": "Scheduled Job Type",
                "server_script": name,
                "create_log": doc.event_frequency not in ("All", "Cron"),
                "method": frappe.scrub(f"{name}-{doc.event_frequency}"),
                "frequency": doc.event_frequency,
                "cron_format": doc.cron_format if doc.event_frequency == "Cron" else None,
                "stopped": doc.disabled,
            }
        ).insert(ignore_permissions=True)


def after_sync():
    ensure_roles()
    ensure_scheduled_jobs()


def after_migrate():
    after_sync()
