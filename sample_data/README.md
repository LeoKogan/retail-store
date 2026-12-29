# Sample data for Retail Store

Anonymized CSV files for Frappe / ERPNext / HRMS **v16** Data Import. Use them on a fresh site to load store operations data and a wholesale supplier with products.

Every name, email, phone number, and street address in this folder is fictional. Emails use `example.com`. Phone numbers use the reserved `555-01xx` range.

## Prerequisites

Complete the ERPNext setup wizard, then install Retail Store (`retail_store`) and run `bench migrate`.

The CSVs assume:

| Setting | Sample value | If your site differs |
| --- | --- | --- |
| Company | `CRAFTED` | Replace `CRAFTED` in every CSV |
| Company abbreviation | `CGS` | Replace `CGS` in warehouse names (`CFM West - CGS`, `Retail - CGS`, …) |
| Currency | `CAD` | Replace `CAD` if needed |
| Time zone | `America/Edmonton` | Optional; used on the sample User |
| Parent warehouse | `Retail - CGS` | Created when Retail Store is installed. If it is missing, add a group warehouse named `Retail` under `All Warehouses` |
| Price lists | `Standard Buying`, `Standard Selling` | Created by the setup wizard |
| UOM | `Nos` | Created by the setup wizard |
| Gender | `Prefer not to say` | Created with ERPNext |
| Supplier naming | Buying Settings → **Supplier Name** | Required so Supplier ID stays `Prairie Craft Wholesale` |
| Employee ID | `TEST-EMP-001` | Provided in the Employee CSV so later files can link to it |

Sample calendar (Monday **2026-12-28** as day 0):

- Previous payroll period: `2026-12-21` to `2026-12-27`
- Current payroll period: `2026-12-28` to `2027-01-10`

Shift those dates if you import on a different week.

## Allow Import

Data Import only lists DocTypes with **Allow Import** enabled. Retail Store enables it for `Store Outlets`, `Store Roles`, `Store Employee Info`, `Store Schedule`, `Store Timesheets`, `Store Sales Targets`, `Store Sales By Employee`, and `Store Sales Commissions`.

If **ToDo** is missing from the Data Import DocType list, enable **Allow Import** on ToDo (Customize Form) before importing `16_todo.csv`.

Import as **System Manager**. Use import type **Insert New Records**, except:

- `08_store_roles.csv`: `Sales Associate` is installed with the app. Use **Update Existing Records** or skip that row.
- `12_store_employee_info.csv`: creating the Employee may already insert a Store Employee Info row. Use **Update Existing Records**.

After importing `09_user.csv`, set a password for `employee@example.com` (User → the sample user). The CSV does not contain a password.

## Import order

Import in this order. Later files link to records created by earlier files.

| File | DocType | Notes |
| --- | --- | --- |
| `01_warehouse.csv` | Warehouse | Three store warehouses in the `Retail - CGS` group |
| `02_branch.csv` | Branch | `CFMW`, `CFMS`, `WHLB` |
| `03_supplier_group.csv` | Supplier Group | `Wholesale` under `All Supplier Groups` |
| `04_supplier.csv` | Supplier | Fictional wholesale supplier |
| `05_address.csv` | Address | Store shop addresses and the supplier billing address |
| `06_contact.csv` | Contact | Supplier contact with email, phone, and Supplier link |
| `07_store_outlets.csv` | Store Outlets | One warehouse per outlet, with hours, hard targets, and duties as child rows |
| `08_store_roles.csv` | Store Roles | Shift roles used by schedules and timesheets |
| `09_user.csv` | User | Staff login `employee@example.com` |
| `10_payroll_period.csv` | Payroll Period | Needed by schedules, timesheets, targets, and commissions |
| `11_employee.csv` | Employee | One Store employee linked to the sample User |
| `12_store_employee_info.csv` | Store Employee Info | Pay type, hourly rate, and commission rates |
| `13_store_schedule.csv` | Store Schedule | Past and upcoming published shifts |
| `14_employee_checkin.csv` | Employee Checkin | Clock-in / clock-out punches for two past shifts |
| `15_store_timesheets.csv` | Store Timesheets | Previous-period timesheet with two time-log rows |
| `16_todo.csv` | ToDo | Staff tasks with Opening / Mid-shift / Closing / Extra |
| `17_store_sales_targets.csv` | Store Sales Targets | Daily outlet targets and actuals |
| `18_store_sales_by_employee.csv` | Store Sales By Employee | Personal sales for the sample employee |
| `19_store_sales_commissions.csv` | Store Sales Commissions | Previous-period commission row |
| `20_brand.csv` | Brand | Wholesale brand |
| `21_item_group.csv` | Item Group | `Wholesale Products` under `All Item Groups` |
| `22_item.csv` | Item | Five wholesale products with supplier, defaults, and reorder rows |
| `23_item_price.csv` | Item Price | Buying and selling prices |
| `24_purchase_order.csv` | Purchase Order | Draft reorder for one wholesale item |

## CSV format

Headers follow the Frappe v16 Data Import template:

- Parent columns use the field **label** (`Warehouse Name`, `Outlet Name`, …).
- When two parent fields share a label, the later column uses the **fieldname**. On Store Outlets, `Address` is the Address link and `address` is the free-text address.
- Child-table columns use `Child Field Label (Child Table Label)`, for example `Day (Outlet Hours)` and `Item Code (Items)`.
- Dates are `YYYY-MM-DD`. Datetimes are `YYYY-MM-DD HH:MM:SS`. Times are `HH:MM:SS`.
- Checkboxes are `0` or `1`.
- Extra child rows leave every parent column blank.

Download a blank template from Data Import if you want to compare headers on your site.

## After import

1. Set the default Company to `CRAFTED` (or your company) in Global Defaults.
2. In **Retail Store Settings**, check that **Outlet Warehouse Group** is `Retail - CGS`.
3. To test the registers, click **Set Up Stores** in the **Store Outlets** list. It creates a register and accounts for the sample stores.
4. Open `/staff`, `/manage-shifts`, `/clock`, `/my-tasks`, and `/sales-goals` as the sample employee or as Administrator.

Purchase Order `PUR-ORD-SAMPLE-0001` is imported as a draft. Submit it from the form if you want a submitted order.
