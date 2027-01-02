"""Hooks for Retail Store, an open-source retail store operations app for ERPNext v16.

* Menu: one menu for the web pages of the retail apps, by role.
* Shop front: the public home page at /shop and the design of the public pages.
* Staff portal: /staff landing, shift scheduling, tasks, sales goals, time clock,
  staff DocTypes, Staff Portal workspace/desktop icon, and optional clock SMS.
* Inventory counts: full or partial counts of a store on the web, by several people at once.
* POS: enhanced presentation of the standard ERPNext Point of Sale,
  register cash counts and quick customer creation.
* Loyalty: points earned on the pre-tax amount.
* Store credit: a customer balance that is a payment method at the till.
"""

app_name = "retail_store"
app_title = "Retail Store"
app_publisher = "Leonardo Kogan"
app_description = "Open-source retail store operations app for ERPNext v16: enhanced POS UI, register cash counts, quick customer creation, pre-tax loyalty, staff portal, shift scheduling, time clock, and sales goals."
app_email = ""
app_license = "AGPL-3.0-or-later"
app_logo_url = "/assets/retail_store/images/retail_store.svg"

required_apps = ["frappe", "erpnext", "hrms"]

add_to_apps_screen = [
	{
		"name": "retail_store",
		"logo": "/assets/retail_store/images/retail_store.svg",
		"title": "Retail Store",
		"route": "/app/staff-portal",
	}
]

# Staff portal records and automation. Retail DocTypes are standard module
# DocTypes under retail_store/retail_store/doctype/.
fixtures = [
    {
        "dt": "Client Script",
        "filters": [
            [
                "name",
                "in",
                [
                    "Sort Hours by Employee",
                    "Sort Time In Timesheet Detail Table",
                ],
            ]
        ],
    },
    {
        "dt": "Custom Field",
        "filters": [
            [
                "name",
                "in",
                [
                    "Employee Checkin-store_shift",
                    "Employee-employee_category",
                    "Employee-retail_commissions_tab",
                    "Employee-preferred_name",
                    "Employee-retail_commission_rate",
                    "Employee-personal_commission_rate",
                    "Employee-retail_commissions_column_break",
                    "Employee-pay_type",
                    "Employee-rate_per_hour",
                    "ToDo-custom_category",
                    "Sales Invoice-external_id",
                    "Sales Invoice-is_backfilled_sale",
                    "POS Closing Entry-till_cash_net_movement",
                    "POS Closing Entry-till_cash_movements_summary",
                    "Sales Invoice-retail_web_register",
                    "Payment Entry-retail_opening_entry",
                    "Sales Invoice-retail_parked",
                    "Sales Invoice-retail_device_id",
                    "Sales Invoice-retail_opening_entry",
                    "Sales Invoice-retail_park_note",
                    "Sales Invoice-retail_exchange_ref",
                    "Sales Invoice-retail_cart",
                    "Sales Invoice-retail_manual_discount_percentage",
                    "Sales Invoice-retail_manual_discount_amount",
                    "Sales Invoice Item-retail_line_note",
                    "Sales Invoice Item-retail_gift_card",
                    "POS Profile-retail_hidden_payment_modes",
                    "Sales Invoice Payment-gift_card",
                    "Sales Invoice-retail_discount_log",
                    "Sales Invoice-retail_discount_applied_by",
                    "Sales Invoice-retail_pricing_rule",
                    "POS Closing Entry-retail_discount_summary",
                    "Purchase Receipt-retail_purchase_order",
                    "Purchase Receipt-retail_receiving_id",
                ],
            ]
        ],
    },
    {
        "dt": "Leave Type",
        "filters": [
            [
                "name",
                "in",
                [
                    "Blocked Time Off",
                ],
            ]
        ],
    },
    {
        "dt": "Notification",
        "filters": [
            [
                "name",
                "in",
                [
                    "A shift has been assigned to you",
                    "Difference between Expected Hours and Worked Hours",
                    "Discrepancy on Register Closure",
                    "Employee Clock Punch",
                ],
            ]
        ],
    },
    {
        "dt": "Role",
        "filters": [
            [
                "name",
                "in",
                [
                    "Sales Associate",
                    "Store Manager",
                    "Sales Store Manager",
                ],
            ]
        ],
    },
    {
        "dt": "Server Script",
        "filters": [
            [
                "name",
                "in",
                [
                    "Alert Missed Schedule Clock In",
                    "Retail Alert on Missed Clock-In",
                    "Assign Payroll Period to Sales Target",
                    "Assign Payroll Period to Shift",
                    "Calculate Store Employee Commissions Details",
                    "Check Entries for Today",
                    "clock_login_destination",
                    "Clock Out Employee After shift is over",
                    "clock_punch",
                    "clock_status",
                    "Create Employee Daily Duties list",
                    "Create Temporary Timesheet for Employees working",
                    "Create Time Sheet for Employee",
                    "Employee Checkin Use Server Time",
                    "Employee Clock In-Out Notification",
                    "Roll Store Shifts to Next Payroll Period",
                    "Retail Store Sales Commissions Hourly Calculation",
                    "Store Shift Lock Past Shifts (Delete)",
                    "Store Shift Lock Past Shifts (Save)",
                    "Update Comissionable Amount",
                    "Update Retail Store Sales Commissions on Timesheet Submit",
                    "Update Worked Hours",
                ],
            ]
        ],
    },
    {
        "dt": "Store Roles",
        "filters": [
            [
                "name",
                "in",
                [
                    "Sales Associate",
                ],
            ]
        ],
    },
    {
        "dt": "Web Form",
        "filters": [
            [
                "name",
                "in",
                [
                    "block-time-off",
                    "employee-clock-in-out",
                ],
            ]
        ],
    },
    {
        "dt": "Web Page",
        "filters": [
            [
                "name",
                "in",
                [
                    "manage-shifts",
                    "my-shifts",
                    "my-tasks",
                    "sales-goals",
                    "clock-in-out",
                ],
            ]
        ],
    },
    {
        "dt": "Website Sidebar",
        "filters": [
            [
                "name",
                "in",
                [
                    "Employee Side Bar",
                ],
            ]
        ],
    },
]


website_route_rules = [
    # Online shop cart, checkout and thank-you page (retail_store/webshop).
    {"from_route": "/cart", "to_route": "shop_cart"},
    {"from_route": "/checkout", "to_route": "checkout"},
    {"from_route": "/checkout-thanks", "to_route": "checkout_thanks"},
    {"from_route": "/staff", "to_route": "staff"},
    {"from_route": "/cash-management", "to_route": "register"},
    {"from_route": "/register-display", "to_route": "register-display"},
    {"from_route": "/register/display", "to_route": "register-display"},
    {"from_route": "/register_display", "to_route": "register-display"},
]

# The old clock form was replaced by /clock.
website_redirects = [
    {"source": r"/employee-clock-in-out(/.*)?", "target": "/clock"},
    # Shoppers see orders, never the quotation pages of the old quote flow.
    {"source": r"/quotations(/.*)?", "target": "/orders"},
]

# Associates land on their clock-in page (/clock) right after login;
# managers keep the staff hub.
role_home_page = {
    "Sales Associate": "clock",
    "Store Associate": "clock",
    "Store Manager": "staff",
    "Sales Store Manager": "staff",
    "Customer": "shop",
}

# Loyalty: earn points on the PRE-TAX amount. See retail_store/loyalty.py.
doc_events = {
    # Uppercase SKU rule: new Items get item_code (and name) in capital letters.
    "Item": {
        "before_insert": "retail_store.sku_case.before_insert",
        "validate": [
            "retail_store.sku_case.validate",
            # External POS ID link: a stored Item.product_id can never be changed,
            # because syncs find the Item by this ID while both systems run.
            "retail_store.item_product_id.validate_product_id_immutable",
        ],
    },
    "Comment": {
        "validate": "retail_store.pos.helcim_close_check.protect_audit",
        "on_trash": "retail_store.pos.helcim_close_check.protect_audit",
    },
    "Helcim Transaction": {
        "before_save": "retail_store.pos.helcim.flag_discarded_sale_approval",
    },
    "Company": {
        "after_insert": "retail_store.install.mark_new_company",
        "on_update": "retail_store.install.setup_new_company",
    },
    "Leave Application": {
        "before_validate": "retail_store.staff.set_web_form_leave_details",
        "on_update": "retail_store.staff.clear_web_form_leave_warnings",
        "validate": "retail_store.staff.validate_web_form_employee",
    },
    "Employee": {
        "validate": "retail_store.employee.set_preferred_name",
    },
    "Employee Checkin": {
        "validate": "retail_store.staff.validate_checkin_employee",
        "on_trash": "retail_store.staff.validate_checkin_employee",
        "after_insert": "retail_store.retail_store.events.employee_checkin.after_insert",
    },
    "Loyalty Point Entry": {
        "before_insert": "retail_store.loyalty.earn_on_pre_tax_amount",
    },
    "POS Profile": {
        "before_validate": [
            "retail_store.pos.walk_in.set_default_customer",
            "retail_store.pos.default_cash.set_cash_default",
        ],
    },
    # Store credit spent and refunded on till invoices. See retail_store/store_credit.py.
    ("POS Invoice", "Sales Invoice"): {
        "before_validate": [
            "retail_store.pos.gift_card_sales.prepare_rows",
            "retail_store.pos.line_pricing.restore_line_prices",
            "retail_store.pos.register_discounts.before_validate_invoice",
        ],
        "validate": [
            "retail_store.backfill.validate_invoice",  # past sales from another system
            "retail_store.store_credit.validate_invoice",
            "retail_store.pos.walk_in.skip_loyalty_points",
            "retail_store.pos.discounts.validate_invoice",  # discount limit per role
            "retail_store.pos.gift_cards.validate_invoice",
            "retail_store.pos.gift_card_sales.validate_invoice",
            "retail_store.pos.register_discounts.validate_selected_discount",
        ],
        "before_submit": "retail_store.pos.stock.before_submit_invoice",
        "on_submit": [
            "retail_store.store_credit.on_submit_invoice",
            "retail_store.pos.gift_cards.on_submit_invoice",
            "retail_store.pos.gift_card_sales.on_submit_invoice",
        ],
        "before_cancel": "retail_store.pos.gift_card_sales.before_cancel_invoice",
        "on_cancel": [
            "retail_store.store_credit.on_cancel_invoice",
            "retail_store.pos.gift_cards.on_cancel_invoice",
            "retail_store.pos.gift_card_sales.on_cancel_invoice",
        ],
    },
    "Payment Entry": {
        "validate": "retail_store.store_credit.validate_payment_entry",
    },
    "POS Closing Entry": {
        "before_submit": "retail_store.pos.helcim_close_check.before_closing_submit",
        "validate": [
            "retail_store.pos.till_cash.adjust_pos_closing_entry",
            "retail_store.pos.register_discounts.add_closing_discount_summary",
        ],
        "on_submit": [
            "retail_store.pos.till_cash.add_closing_movements_comment",
            "retail_store.pos.register.on_closing_submit",
            "retail_store.pos.register_discounts.add_closing_discount_summary",
        ],
    },
}

# Cancelling an invoice adds an opposite Store Credit Entry instead of cancelling the first one.
auto_cancel_exempted_doctypes = ["Store Credit Entry"]

# The POS sets a customer's loyalty program twice at once. See retail_store/loyalty.py.
override_whitelisted_methods = {
    # Guest cart and listings without hidden test items. See retail_store/webshop/cart.py.
    "webshop.webshop.shopping_cart.cart.update_cart": "retail_store.webshop.cart.update_cart",
    "webshop.webshop.api.get_product_filter_data": "retail_store.webshop.cart.get_product_filter_data",
    "webshop.templates.pages.product_search.search": "retail_store.webshop.cart.search_products",
    "erpnext.accounts.doctype.sales_invoice.sales_invoice.set_loyalty_program": "retail_store.loyalty.set_loyalty_program",
    # Till staff can't read Address, and don't need to. See retail_store/pos/address.py.
    "frappe.contacts.doctype.address.address.get_address_display": "retail_store.pos.address.get_address_display",
    "erpnext.accounts.party.get_party_details": "retail_store.pos.address.get_party_details",
    # A closing counts every cashier on the register. See retail_store/pos/shared_closing.py.
    "erpnext.accounts.doctype.pos_closing_entry.pos_closing_entry.get_invoices": "retail_store.pos.shared_closing.get_invoices",
}

extend_doctype_class = {
    "Item": ["retail_store.webshop.item.ItemPreviousVersionMixin"],
    "POS Closing Entry": ["retail_store.pos.shared_closing.SharedRegisterMixin"],
    "POS Invoice": ["retail_store.pos.address.TillAddressMixin"],
    "Sales Invoice": ["retail_store.pos.address.TillAddressMixin", "retail_store.pos.stock.BelowZeroMixin"],
    # Deliveries and counts of a product that the register sold below zero. See retail_store/pos/stock.py.
    "Purchase Receipt": ["retail_store.pos.stock.BelowZeroMixin"],
    "Purchase Invoice": ["retail_store.pos.stock.BelowZeroMixin"],
    "Stock Entry": ["retail_store.pos.stock.BelowZeroMixin"],
    "Stock Reconciliation": ["retail_store.pos.stock.BelowZeroMixin"],
}

doctype_js = {
    "Customer": "public/js/customer_store_credit.js",
    "Store Shift": "public/js/store_shift.js",
}

# Show the linked outlet on the ERPNext Warehouse form.
override_doctype_dashboards = {
    "Warehouse": "retail_store.retail_store.doctype.store_outlets.store_outlets.warehouse_dashboard",
}

# POS (/app/point-of-sale). Nothing in erpnext core is edited.
#
# * pos_loader.js   lets the files below patch ERPNext's POS classes before
#                   the page starts (must stay first).
# * pos_register.js opening and closing the register by counting bills and
#                   coins (server side: retail_store/pos/cash.py). The result is a
#                   standard POS Opening / Closing Entry plus a Register Cash
#                   Count with the breakdown.
# * pos_customer.js "+ New customer" beside the cart's customer search
#                   (server side: retail_store/pos/customer.py).
# * pos_store_credit.js  the customer's balance on the payment screen, and
#                   refunds to store credit (server side:
#                   retail_store/store_credit.py).
# * pos_retail.js / .css  Retail store POS layout. CSS is scoped to
#                   body.retail-pos-ui, which the JS adds on the POS
#                   route only. Scan-to-cart behaviour is unchanged.
#
# CSS is included desk-wide because it is scoped by class; the JS only loads
# with the POS page.
#
# Rollback: remove a file from page_js (or the whole block), then
#   bench build --app retail_store && bench --site <site> clear-cache
# Temporary disable of the restyle in the browser:
#   localStorage.setItem("retail_pos_style", "off"); location.reload();
# Show the item tile grid again:
#   localStorage.setItem("retail_pos_show_grid", "1"); location.reload();
# Partial search results appear automatically while the search box has
# text; the grid hides again when the box is cleared.
# Asks for the stores while the site has none (server side: retail_store/store_setup.py).
app_include_js = [
    "/assets/retail_store/js/old_addresses.js",
    "/assets/retail_store/js/store_setup.js",
    "/assets/retail_store/js/employee_navigation.js",
    "/assets/retail_store/js/desk_web_switch.js",
]
extend_bootinfo = [
    "retail_store.store_setup.extend_bootinfo",
    "retail_store.employee_navigation.extend_bootinfo",
]

app_include_css = [
    "/assets/retail_store/css/pos_retail.css",
    "/assets/retail_store/css/pos_register.css",
]
page_js = {
    "point-of-sale": [
        "public/js/pos_loader.js",
        "public/js/pos_register.js",
        "public/js/pos_till_cash.js",
        "public/js/pos_customer.js",
        "public/js/pos_store_credit.js",
        "public/js/pos_retail.js",
    ]
}

before_install = "retail_store.install.before_install"
after_install = "retail_store.install.after_install"
after_app_install = "retail_store.pos.permissions.grant_store_associate"
before_migrate = "retail_store.install.before_migrate"
after_sync = "retail_store.install.after_sync"
after_migrate = "retail_store.install.after_migrate"

web_include_css = [
    "/assets/retail_store/css/web_register.css",
    "/assets/retail_store/css/retail_menu.css",
    "/assets/retail_store/css/crafted_brand.css",
    "/assets/retail_store/css/shop_front.css",
]

web_include_js = [
    "/assets/retail_store/js/clock_login.js",
    "/assets/retail_store/js/web_desk_switch.js",
    "/assets/retail_store/js/retail_menu.js",
    "/assets/retail_store/js/shop_front.js",
    "/assets/retail_store/js/shop_checkout.js",
    "/assets/retail_store/js/shop_search.js",
    "/assets/retail_store/js/shop_listing.js",
]

# One menu for the web pages of the retail apps, by role. Other apps add entries with
# the hook retail_menu_items. See retail_store/menu.py.
# The public shop's design and home page: retail_store/shop_front.py.
update_website_context = [
	"retail_store.menu.update_website_context",
	"retail_store.assets.update_website_context",
	"retail_store.branding.update_website_context",
	"retail_store.shop_front.update_website_context",
	"retail_store.webshop.portal.update_website_context",
]

standard_portal_menu_items = [
    {
        "title": "My Shifts",
        "route": "/manage-shifts",
        "reference_doctype": "Store Shift",
        "role": "Employee"
    },
    {
        "title": "My Tasks",
        "route": "/my-tasks",
        "reference_doctype": "ToDo",
        "role": "Employee"
    },
    {
        "title": "My Time Off Requests",
        "route": "/clock#time-off",
        "reference_doctype": "Leave Application",
        "role": "Employee"
    },
    {
        "title": "Clock In/Out",
        "route": "/clock",
        "reference_doctype": "Employee Checkin",
        "role": "Employee"
    },
    {
        "title": "Sales Goals",
        "route": "/sales-goals",
        "reference_doctype": "Store Sales Targets",
        "role": "Employee"
    }
]


# Help menu links
help_menu = [
	{"label": "Report Bug", "url": "https://github.com/LeoKogan/retail-store/issues/new?template=bug_report.yml", "target": "_blank"},
	{"label": "Request Feature", "url": "https://github.com/LeoKogan/retail-store/issues/new?template=feature_request.yml", "target": "_blank"},
	{"label": "Support on Ko-fi", "url": "https://ko-fi.com/leonardokogan", "target": "_blank"},
]

# A count remembers the documents it made. That must not stop a manager from deleting a draft to refuse it.
ignore_links_on_delete = ["Store Inventory Count Line"]

# Just before the hourly commission script, so that it uses the latest sales.
scheduler_events = {
    "cron": {
        "50 * * * *": ["retail_store.sales.fill_sales_from_till"],
        # Sales emails and product health run a few minutes after the sales are filled in.
        # Each one sends only when it is turned on in Retail Store Settings.
        "5 * * * *": [
            "retail_store.sales_reports.run_hourly",
            "retail_store.product_health.run_hourly",
        ],
    },
}

# The company's goal on the Sales Goals page.
jinja = {
    "methods": ["retail_store.site_branding.retail_branding", "retail_store.assets.retail_asset", "retail_store.goals.get_company_goal", "retail_store.pos.receipt.code128_svg", "retail_store.branding.resolve_logo", "retail_store.pos.receipt.receipt_logo", "retail_store.pos.receipt.receipt_tax_label", "retail_store.pos.receipt.receipt_legal_name", "retail_store.pos.receipt.receipt_gst_number", "retail_store.pos.receipt.cashier_first_name", "retail_store.pos.receipt.receipt_datetime", "retail_store.pos.receipt.payment_datetime", "retail_store.pos.receipt.is_gift_receipt"],
}

# Guests opening / see the shop home. Logged-in users keep their own home page.
before_request = ["retail_store.webshop.portal.set_guest_home"]
on_session_creation = ["retail_store.webshop.portal.on_session_creation"]

has_website_permission = {
    "Sales Order": "retail_store.webshop.permissions.has_website_permission",
    "Sales Invoice": "retail_store.webshop.permissions.has_website_permission",
    "Delivery Note": "retail_store.webshop.permissions.has_website_permission",
    "Payment Request": "retail_store.webshop.permissions.has_website_permission",
    "Quotation": "retail_store.webshop.permissions.has_website_permission",
}

has_permission = {
    "Sales Order": "retail_store.webshop.permissions.has_permission",
    "Sales Invoice": "retail_store.webshop.permissions.has_permission",
    "Delivery Note": "retail_store.webshop.permissions.has_permission",
    "Payment Request": "retail_store.webshop.permissions.has_permission",
    "Quotation": "retail_store.webshop.permissions.has_permission",
}

permission_query_conditions = {
    "Sales Order": "retail_store.webshop.permissions.permission_query",
    "Sales Invoice": "retail_store.webshop.permissions.permission_query",
    "Delivery Note": "retail_store.webshop.permissions.permission_query",
    "Payment Request": "retail_store.webshop.permissions.payment_request_query",
}
