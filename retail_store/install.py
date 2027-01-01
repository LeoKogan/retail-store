"""Installation helpers for a fresh Retail site."""

import json
import os

import frappe

from retail_store.employee import grant_pay_rights
from retail_store.pos.permissions import grant_till_rights

RETAIL_WAREHOUSE_GROUP = "Retail"


def _read(*parts):
    with open(frappe.get_app_path("retail_store", *parts), encoding="utf-8") as f:
        return json.load(f)


def ensure_roles():
    """Create missing roles without changing roles that already exist."""
    for role in _read("fixtures", "role.json"):
        if not frappe.db.exists("Role", role["name"]):
            frappe.get_doc(dict(role)).insert(ignore_permissions=True)


def ensure_till_cash_reasons():
    """Seed default Till Cash Reasons without overwriting site-configured contra accounts."""
    if not frappe.db.exists("DocType", "Till Cash Reason"):
        return
    for reason in _read("seed_data", "till_cash_reason.json"):
        if not frappe.db.exists("Till Cash Reason", reason["name"]):
            frappe.get_doc(dict(reason)).insert(ignore_permissions=True)


def before_install():
    ensure_roles()


def after_install():
    grant_till_rights()
    from retail_store.staff_notifications import seed_defaults

    seed_defaults()
    grant_pay_rights()
    ensure_till_cash_reasons()
    # Patches don't run on a fresh install, so do the same setup here.
    from retail_store.patches.v0_6.allow_till_discounts_by_role import execute as allow_till_discounts

    allow_till_discounts()
    from retail_store.patches.v0_7.setup_web_pos import execute as setup_web_pos

    setup_web_pos()

    from retail_store.pos.exchange import ensure_exchange_clearing
    for company in frappe.get_all("Company", pluck="name"):
        try:
            ensure_exchange_clearing(company)
        except Exception:
            frappe.log_error(title="Exchange Clearing setup")

    from retail_store.patches.v0_7.seed_discount_limits_by_role import execute as seed_discount_limits

    seed_discount_limits()

    # Patches don't run on a fresh install. Store report defaults that a Single
    # never saved, without turning any send switch on.
    from retail_store.patches.v0_8.seed_report_settings_defaults import execute as seed_report_settings

    seed_report_settings()

    from retail_store.till_cash_setup import setup_all_till_cash

    setup_all_till_cash()

    # Patches don't run on a fresh install: create the External POS ID-link fields.
    from retail_store.external_pos_id_link import setup_id_link_fields

    setup_id_link_fields()

    company = frappe.db.get_single_value("Global Defaults", "default_company")
    if not company:
        companies = frappe.get_all("Company", pluck="name", limit=2)
        # No company yet: setup_new_company does this later. Several: a person has to choose.
        if len(companies) != 1:
            return
        company = companies[0]
    ensure_retail_warehouse_group(company)


def mark_new_company(doc, method=None):
    """Company after_insert. ERPNext adds the company's warehouses later, in on_update."""
    doc.flags.retail_new_company = True


def setup_new_company(doc, method=None):
    """Company on_update: cover sites where Retail Store was installed before the first company."""
    if not doc.flags.pop("retail_new_company", None) or frappe.db.count("Company") != 1:
        return
    ensure_retail_warehouse_group(doc.name)


def ensure_retail_warehouse_group(company):
    """Add the group that store warehouses go in, and select it in Retail Store Settings.

    The store warehouses themselves are created by the user.
    """
    if frappe.db.get_single_value("Retail Store Settings", "outlet_warehouse_group"):
        return

    existing = frappe.db.get_value(
        "Warehouse",
        {"warehouse_name": RETAIL_WAREHOUSE_GROUP, "company": company},
        ["name", "is_group"],
        as_dict=True,
    )
    if existing:
        # A normal warehouse with this name can hold stock, so leave it alone.
        group = existing.name if existing.is_group else None
    else:
        root = frappe.db.get_value(
            "Warehouse", {"company": company, "is_group": 1, "parent_warehouse": ["is", "not set"]}, "name"
        )
        if not root:
            return
        group = (
            frappe.get_doc(
                {
                    "doctype": "Warehouse",
                    "warehouse_name": RETAIL_WAREHOUSE_GROUP,
                    "company": company,
                    "is_group": 1,
                    "parent_warehouse": root,
                }
            )
            .insert(ignore_permissions=True)
            .name
        )

    if group:
        frappe.db.set_single_value("Retail Store Settings", "outlet_warehouse_group", group)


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
    ensure_till_cash_reasons()
    ensure_scheduled_jobs()


def after_migrate():
    after_sync()
    # Frappe imports fixtures before after_migrate. Restore only blank account mappings.
    from retail_store.till_cash_setup import setup_all_till_cash

    setup_all_till_cash()
    # New POS Profiles start with discount and rate editing allowed. Only adds the
    # default if nobody set one; profiles someone switched off stay off.
    from retail_store.patches.v0_6.allow_till_discounts_by_role import (
        default_new_pos_profiles_to_allow_discounts,
    )

    default_new_pos_profiles_to_allow_discounts()
    from retail_store.patches.v0_7.setup_web_pos import execute as setup_web_pos

    setup_web_pos()
    from retail_store.pos.permissions import hide_desk_pos_tiles

    hide_desk_pos_tiles()

    from retail_store.pos.exchange import ensure_exchange_clearing
    for company in frappe.get_all("Company", pluck="name"):
        try:
            ensure_exchange_clearing(company)
        except Exception:
            frappe.log_error(title="Exchange Clearing setup")

    from retail_store.patches.v0_7.seed_discount_limits_by_role import execute as seed_discount_limits

    seed_discount_limits()

    from retail_store.patches.v0_8.seed_report_settings_defaults import execute as seed_report_settings

    seed_report_settings()

    # Online shop: checkout on, payment gateways, categories and navigation.
    if "webshop" in frappe.get_installed_apps():
        from retail_store.webshop.setup import setup_all

        try:
            setup_all()
        except Exception:
            frappe.log_error(title="Webshop setup")

    # External POS ID link: keep the ID fields owned by retail_store on every migrate,
    # so they survive uninstalling the temporary migration app temp_mig. Idempotent.
    from retail_store.external_pos_id_link import setup_id_link_fields

    setup_id_link_fields()
