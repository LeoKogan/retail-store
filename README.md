# Retail for ERPNext

Retail is a free, open-source Frappe/ERPNext v16 app built specifically for
**retail stores**. It adds store-floor operations on top of ERPNext and HRMS:
a streamlined point of sale, register cash counts, loyalty points, and a staff
portal for scheduling, attendance, tasks and sales goals. It works for a single
store or multiple outlets and installs on a brand-new site with no existing
business data.

## Features

### Point of sale
- **Web register** at `/register`: sell screen that writes the same Sales
  Invoices as the desk till. It takes cash, gift cards, store credit and, with
  the Helcim Integration app, cards.
  Open and close the shift, search or scan items, park and retrieve sales
  on the same browser, take split payments, and print or email the receipt.
  Cashiers can change a line's price or discount within the limit of their role.
- **Gift card sales** on the web register: scan a printed card or create a number,
  enter the amount and take payment. The amount is recorded as money owed to
  the customer: no tax, no discount, no loyalty points, and it doesn't count for
  sales goals or commissions until the card is spent. An unused card can be
  returned. Managers can also issue a card without a sale from **Catalog > Gift
  cards**; its value is recorded as a cost. Turn it on with **Retail Store Settings > Set Up Gift Cards**.
- **Returns and exchanges** on the web register: pick the sale in Sales history.
  Returned items pay for the new ones, and only the difference is paid or
  refunded, in cash, to the gift card it was paid with, or as store credit.
  Card refunds and sales on account are credited in the Desk.
- **Customer display** at `/register-display`, where customers can add themselves to the sale, and customer lookup at `/customers`.
- **Catalog** at `/catalog`: products, promotions, price books, brands,
  suppliers, tags, categories and gift cards. **Add product** stays off
  until **Retail Store Settings > Allow Add Product** is turned on
  (the previous till stays the product master until the 1 Feb 2027 cutover).
- **Enhanced POS UI**: a clean layout for the standard ERPNext Point of Sale,
  with barcode scanning and item search, and the cart on the right.
- **Register cash counts**: open and close the register by counting bills and
  coins. Closing uses a blind count, and managers receive an email alert when
  the counted cash differs from the expected amount.
- **Quick customer creation**: add a customer from the POS with a name and an
  optional phone number or email.
- **Pre-tax loyalty points**: customers earn loyalty points on the amount
  before tax, with returns handled accordingly.
- **Store credit**: any customer can hold a balance and pay with it at the
  till, alone or together with cash or card. Returns can be refunded to store
  credit, and every change is listed under **Store Credit Entry**.

- **Discount limits by role**: till users can edit discounts and rates, but a
  sale is refused when a line ends up more than 25% below its price list rate
  for employees, or more than 50% for Store Manager and Sales Store Manager.
  System Manager and Administrator have no limit. The two limits are in
  **Retail Store Settings > POS Discounts**. The line discount, a rate typed in
  by hand and the invoice discount count together, so they can't be stacked
  past the limit. Returns, backfilled sales and Sales Invoices that aren't POS
  sales aren't checked. On migrate, every POS Profile gets *Allow User to Edit
  Discount* and *Allow User to Edit Rate* turned on, and new POS Profiles start
  with both on.

- **Past sales from another system**: import them as Sales Invoices with
  `external_id` (the sale's ID in that system; a second import of the same
  sale is refused) and `is_backfilled_sale = 1`. Marked sales earn no loyalty
  points and leave store credit alone, also when they are cancelled or returned
  later. Only a System Manager can set these fields.

### Shop front

- A public home page at `/shop` and one design for the public pages, for sites that sell through the Webshop app.
- Off until **Use the Shop Front** is checked in *Shop Front*, which also holds the texts, pictures, colours and fonts. The menu and footer links are in *Website Settings*; stores and hours come from *Store Outlets*.
- To make it the first page of the website, set *Website Settings > Home Page* to `shop`.

### Receiving stock
- **`/receiving`**: add a supplier's delivery to a store's stock on the web, in
  the **Receive Stock** section of the menu, below **Catalog**. Start from one of the supplier's open
  Purchase Orders, or from the store and the supplier without an order. Scan
  the barcode, SKU or the supplier's own product number.
- Store staff scan and save. **Complete** needs a manager (Store Manager, Sales
  Store Manager, Stock Manager or System Manager), who also sees and sets the
  costs. Completing it adds the products to the stock.
- Each delivery is a standard Purchase Receipt, so the supplier's bill is made
  from it in the Desk. What an order still misses keeps waiting for the next
  delivery. Extra pieces are received on a line without the order.
- Purchase Orders are made in the Desk. Products with batch or serial numbers
  are received there too.
- Only products of the delivery's supplier can be picked: the supplier is on the
  product as a supplier or default supplier, or the product is on the order. A
  manager can link a product that has no supplier yet while receiving.
- Consigned products are refused: they come in with a consignor drop-off.

### Inventory counts
- **`/inventory-count`**: count a store's stock on the web, in the **Store**
  section of the menu. A manager starts a count or plans it for later. A **full**
  count has every product in the store's warehouse. A **partial** count has the
  suppliers, brands, item groups or products (up to 250 pasted SKUs) you choose.
  Inactive products can be included.
- **Several people count at once**, on computers or phones. Scans of the same
  product add up. Scans made while the connection is down are sent when it is
  back, as long as the page stays open.
- **Review** shows uncounted, unmatched, matched and excluded products, with the
  difference in units and cost. **Complete** needs the role **Store Manager**. It
  sets the stock to what was counted, with standard Stock Reconciliations.
  Products nobody counted go to 0, unless they are excluded.
- The store can stay open: a sale after a product was counted is kept. A product
  that is sold or received between two scans is marked, to be counted again.
- Products with batch or serial numbers aren't included. Count those in the Desk.
- Other apps can take over their own products with the hook
  `retail_inventory_count_handlers`. Retail Consignor Management does this for
  consigned products: completing the count creates consignor adjustments that
  wait for a Consignor Manager.
- Large counts are completed by a background job, so a worker must be running.

### Staff and store management
- **\`/staff\`**: staff portal landing page with links to employee tools.
- **\`/clock\`**: time clock for clocking in and out and reviewing time, with
  optional SMS confirmations and missed clock-in alerts.
- **\`/manage-shifts\`**: shift scheduling by outlet, with publishing and
  locking of past shifts.
- **\`/my-shifts\`**: employees' own shifts, with calendar export.
- **\`/my-tasks\`**: tasks assigned to the employee.
- **\`/sales-goals\`**: sales targets and actual sales by outlet.
- **Timesheets and commissions**: build timesheets from clock entries and
  calculate employee commissions.
- **Outlet duties**: generate daily employee duties from each outlet's
  opening, mid-shift, closing and extra tasks.
- Time-off requests through the staff portal.

## Requirements

- Frappe v16
- ERPNext v16
- HRMS v16 (Frappe HR)
- Python 3.10 or later
- Server Scripts enabled on the site (\`server_script_enabled = 1\`)

## Installation

Install Frappe, ERPNext and HRMS v16 on your bench and complete the ERPNext
setup wizard for your site. Enable Server Scripts **before** installing Retail:

\`\`\`bash
bench --site <site> set-config server_script_enabled 1
bench get-app https://github.com/LeoKogan/retail.git
bench --site <site> install-app retail
bench --site <site> migrate
bench build --app retail
\`\`\`

On Frappe Cloud, enable Server Scripts in the site configuration.

## Post-install setup

1. Set the default Company and the site time zone in **Global Defaults** and
   **System Settings**. The time clock and shift pages use the site's time zone,
   and the staff portal displays the default Company's name.
2. Add your stores. While the site has no outlets, the app asks a System Manager
   for them when they open the desk. You can also click **Set Up Stores** in the
   **Store Outlets** list or in **Retail Store Settings**. Enter each store's
   name and address. The app creates its warehouse, branch, address, outlet,
   register and accounts, after showing you the list.
   - Installing the app adds a **Retail** group under \`All Warehouses\` and
     selects it in **Retail Store Settings**. Store warehouses go in that group,
     and outlets can only use warehouses from it, which keeps places like Goods
     In Transit out of the list. Warehouses already in the group are offered in
     the setup, so nothing is created twice.
   - If the site has several companies and no default company, the setup asks
     which one owns the stores.
   - Each warehouse belongs to one outlet. Only a System Manager or Store Manager
     can change it, and they also need an ERPNext role that can read warehouses,
     such as \`Stock User\`.
   - Add outlet hours, goals and duties as needed. **Show in Shift Schedule**
     decides which outlets appear in \`/manage-shifts\`. The External ID is
     optional.
3. Create any additional **Store Roles**. The app installs \`Sales Associate\`.
4. Create **Payroll Periods** for the company, covering the current and
   following periods.
5. Create **Employees** linked to Users. Set the employee category to \`Store\`
   for staff who should appear in the shift schedule. Assign \`Employee\` and
   \`Sales Associate\` to staff, and \`Store Manager\` or \`Sales Store Manager\` to
   managers. These roles, and the consignment app's \`Store Associate\`,
   include the rights to use the till: open and
   close a register, sell, take returns and add customers. Change them in
   **Role Permissions Manager**; updates don't add them back.
   The **Store & Commissions** tab of the Employee holds the preferred name, both
   commission rates (0.1% to start with), the pay type and the hourly rate. `HR User`
   and `HR Manager` change them, `Store Manager` and `Sales Store Manager` can read
   the rates and pay, and other staff can't see those on the Employee.
   Keep **Create User Permission** ticked on each Employee. Without it, the
   standard Frappe HR rights let anyone with the \`Employee\` role read other
   people's employee, check-in and leave records. Nobody can add, change or
   delete a check-in for someone else without \`HR User\` or \`HR Manager\`.
   Give \`HR User\` to store managers who correct check-ins, and to the user of
   a time clock device.
6. Check the registers. **Set Up Stores** creates a **POS Profile** for each store,
   and for stores that were already there without one. A warehouse that already
   has a POS Profile keeps it unchanged. Your user needs the \`Accounts Manager\`
   role. Then add Items, and check the default Customer Group and Territory in
   **Selling Settings**.
   - **Cash:** each store gets its own cash payment method and account, such as
     \`CFM West Cash\`, because ERPNext links a payment method to one account per
     company. Untick **Keep each store's cash in its own account** to share one.
   - **Default:** cash is the default payment method on every register, the
     store's own cash if it has one. A new POS Profile without cash gets it.
   - **Cards and other methods:** all stores share them, with one account per
     method. Leave the account empty in the setup to create it.
   - **Sales per store:** each store gets a cost center, which its register puts
     on every sale. The Profit and Loss Statement can be filtered by it. An item,
     item group or brand with its own selling cost center keeps that one.
   - **Walk-in customer:** every register starts each sale with one shared
     customer, \`Walk-in Customer\` unless you already use another. Staff can pick
     a different customer. A POS Profile saved without a Customer gets it too.
     The walk-in customer earns no loyalty points and holds no store credit.
   - **Addresses:** the till roles can't read addresses. They see the company's
     own address, and a customer's address is left off the sales they make.
   - **Rounding:** the setup offers to turn on **Disable Rounded Total** in
     **Global Defaults**. Otherwise ERPNext rounds each sale to a whole dollar
     for currencies such as CAD that have no smallest fraction set.
   - If you create a POS Profile yourself, turn on **Automatically Add Filtered
     Item To Cart**, which barcode scanning needs, and turn off **Set Grand Total
     to Default Payment Method**. With it on, choosing a card still records cash.
7. Optionally create a **Loyalty Program** for the company. For 5% rewards, set
   the collection factor to \`0.2\` and the conversion factor to \`0.01\`, and
   assign the program to customers or the POS Profile.
8. Optionally choose **Set Up Store Credit** in **Retail Store Settings**. It
   adds the \`Store Credit\` payment method, a liability account for what you
   owe customers and an expense account for credit you give, then offers it on
   the company's tills. To add or remove credit, open the customer and use the
   **Store Credit** menu. The **Store Credit Balances** report lists who holds
   credit. ERPNext only accepts Bank, Cash or Receivable accounts on a payment
   method, so the liability account has the type \`Bank\`.
9. Configure a default outgoing **Email Account** and set the Company's email
   address. Optionally override notification recipients with a comma-separated
   global default:
   \`frappe.db.set_default("retail_notification_email", "<email>,<email>")\`.
10. Optionally configure **SMS Settings** to send clock-in/out text messages.
   Without an SMS gateway, Retail skips these messages.
11. Ensure the scheduler is enabled. Create **Store Shift** shifts and
    **Sales Targets** as needed.
    - Set a **Leave Approver** on each employee, so that requests from the
      **Time Off** section of **/clock** reach a manager. Blocked days need no leave
      allocation and don't change pay.
    - Every hour the app fills **Actual Sales** on Store Sales Targets, and
      Store Sales By Employee, from the till: before tax, after discounts and
      less returns, for the current payroll period. This replaces amounts
      typed in for days that have till sales. A store needs its
      warehouse on the Store Outlet, and a register (POS Profile) that uses
      that warehouse. Sales count for the
      employee whose own user is signed in at the till.
    - On each **Store Outlet**, fill in **Keeps the Lights On** (tab Store Hours
      and Sales Goals): the least the store must sell on each day of the week,
      month by month. A new store starts with 100 for every day, and open from
      9:00 to 17:00 all week. Store Managers can change both. The app adds today's Store
      Sales Targets record for every open store. The day's goal is this amount
      or the **Target for the Day**, whichever is higher. The target is the
      store's sales on the same weekday last year (52 weeks earlier) plus the
      outlet's **Sales Target Increase**, and can be typed over. A change counts from
      today on; days that are over keep their goal.
    - The **company goal** on the Sales Goals page is all store goals together
      plus last year's **Online and other sales** (52 weeks earlier) and the
      **Online and Other Sales Target Increase** in Retail Store Settings.
      Those are every Sales Invoice that doesn't belong to a store. Invoices
      from a store's warehouse count for that store, in its sales today and
      in its goal the next year, so give other sales their own warehouse. The
      company goal doesn't change commissions.
    - An approved (submitted) timesheet keeps its hours. If the person works more
      in the same payroll period, that time goes on a second timesheet (its name
      ends in `_2`), which a manager checks and approves too. Both count for
      commissions.
    - A manager who approves other people's timesheets in the Desk must have
      **Create User Permission** off on their own Employee record. With it on,
      ERPNext shows them only their own records.
12. To load fictional store, staff, and wholesale records, import the CSV files
    in [`sample_data/`](sample_data/README.md) with **Data Import**, in the
    order listed there.

## Register cash counts

Opening the POS shows **Open Register**, where the cashier counts bills and
coins. **Menu > Close the POS** closes the register with a blind count.
Each count is saved as a **Register Cash Count**. If a closing count is more
than 1 currency unit over or short, the **Discrepancy on Register Closure**
notification emails the Sales Manager role with the register, cashier,
expected amount, counted amount, over/short and the cashier's note.
Bill and coin counting is available for CAD companies; other currencies use a
single cash amount.

The web register's **Cash management** page records cash in and cash out, lists the current shift`s submitted movements newest first, and shows the same expected cash as the Close register page.

Website CSS and JavaScript use content-based version URLs from `retail_store/assets.py`, so browsers load changed files after a deployment without manually changing asset versions.

## Project structure

| Path | Purpose |
|------|---------|
| \`retail/hooks.py\` | App hooks, fixtures, routes, document events and assets |
| \`retail/install.py\` | Creates required roles and ensures scheduled jobs exist |
| \`retail/retail/doctype/\` | DocTypes for outlets, staff, shifts, timesheets, commissions and registers |
| \`retail/fixtures/\` | Roles, custom fields, scripts, notifications, web pages, web forms and sidebar |
| \`retail_store/www/\` | Staff portal, web register (\`/register\`), customer display, catalog |
| \`retail_store/templates/\` | Staff portal navigation and the POS receipt print format |
| \`retail/pos/\` | Register cash count and quick customer server code |
| \`retail/public/\` | POS and shift scheduling JavaScript and CSS |
| \`retail/loyalty.py\` | Loyalty points earned on the pre-tax amount |
| \`retail/patches/\` | Upgrade and clean-up patches |

Every \`bench migrate\` re-applies the files in \`retail/fixtures/\`. Make lasting
changes there, or on a test site followed by
\`bench --site <site> export-fixtures --app retail\`. See
[Automation](retail/retail/automation/README.md) for details.

Store site-specific credentials in \`site_config.json\` or a Frappe **Password**
field.

## Tests

\`\`\`bash
python3 -m unittest discover -s retail_store/tests -t .   # no site needed
bench --site <site> run-tests --module retail_store.tests.test_web_register   # one file on a site
\`\`\`

GitHub runs both kinds on every pull request, on a new ERPNext v16 site. See .github/workflows/ci.yml.

## Contributing

Bug reports and pull requests are welcome on
[GitHub](https://github.com/LeoKogan/retail).

## License

Retail is licensed under the **GNU Affero General Public License v3.0 or later**
(AGPL-3.0-or-later). See [LICENSE](LICENSE) for the full text.


## Web register card payments with Helcim

Cancelling a card payment on the web register rechecks every open card attempt on that sale with Helcim. If a payment was approved, the register records it. Otherwise, the cashier can cancel all open attempts without a manager. The audit log records the cashier and the result of the Helcim recheck. Sending the payment again closes earlier timed-out attempts as superseded only after confirming they were not approved.

Helcim Integration has no API to cancel a request on the card reader or clear a device request. Helcim's Payment Hardware API sends a purchase to the device and reports cancellation on the device through a webhook. The cashier must cancel on the physical reader or wait for its timeout; **the reader may still show the amount until it times out**. The Refund and Reverse APIs apply to completed charges and are not used to cancel waiting payments.

Discarding a draft rechecks all of its card attempts with Helcim and refuses if any is approved or pending. The Helcim Transaction records are retained with their invoice link cleared, and an audit comment stores the discarded invoice number. A late approval on such a record is flagged for reconciliation.

On reload, only a draft matching both the current browser and cashier is restored automatically. Other recoverable card drafts, including older drafts without a device ID or web-register marker, are listed under **Retrieve sale** on the same POS Profile.
