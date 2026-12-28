# Automation

Everything that runs on the site (Server Scripts, Client Scripts,
Notifications, Custom Fields, Web Pages, Web Forms) has exactly one copy, in
`retail/fixtures/`, registered in `retail/hooks.py`. Edit it there.

## How functionality runs
1. Clock SMS: `retail.retail.events.employee_checkin.after_insert` (hooks `doc_events`)
2. Store Schedule Desk JS: `doctype_js` -> `public/js/store_schedule.js`
3. Fixtures are re-applied on every `bench migrate`, so changes made directly
   on a site are overwritten. Make them in `retail/fixtures/` (or on a test
   site, then `bench --site <site> export-fixtures --app retail`).

## Site-specific settings
Links use the current site's URL. Dates and times use the site's system time
zone. Notification emails go to the global default `retail_notification_email`
if set, otherwise to the default Company's email, otherwise to enabled HR
Managers or System Managers.

## Custom Fields
- `Employee Checkin.store_schedule`: read-only Link to `Store Schedule`, set on
  insert by the Server Script "Employee Checkin Use Server Time".
- `Employee.employee_category`: Select (Store/Corp, default Store).
  manage-shifts lists and assigns only Store employees; Corp = office/admin/bot accounts.
- `ToDo.custom_category`: Select (Opening / Mid-shift / Closing / Extra) for staff duties.
