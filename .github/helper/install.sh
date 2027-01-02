#!/bin/bash
# Build a throwaway ERPNext v16 site for the automatic tests on GitHub.
#
#   install.sh <app>...   each app is a folder with a git checkout in it, installed in that order
#
# Needs MariaDB on 127.0.0.1:3306 (root password "root"), Redis, Python 3.14, Node 24 and yarn.
# The site has a Canadian company, last year's and this year's fiscal year, and never sends email.
set -euo pipefail

BENCH="${BENCH_PATH:-$HOME/frappe-bench}"
BRANCH="${FRAPPE_BRANCH:-version-16}"
SITE=test_site
YEAR=$(date +%Y)
LAST=$((YEAR - 1))

bench init --skip-assets --no-backups --frappe-branch "$BRANCH" --python "$(command -v python3.14)" "$BENCH"
cd "$BENCH"

for app in erpnext hrms; do
	bench get-app --skip-assets --branch "$BRANCH" "https://github.com/frappe/$app"
done
apps=(erpnext hrms)
for path in "$@"; do
	bench get-app --skip-assets "$path"
	apps+=("$(basename "$(git -C "$path" ls-files '*/hooks.py' | head -1 | xargs dirname)")")
done
bench setup requirements --dev

redis-server config/redis_cache.conf --daemonize yes
redis-server config/redis_queue.conf --daemonize yes

# The tests need no built CSS and JavaScript, only an (empty) list of it.
mkdir -p sites/assets
echo '{}' > sites/assets/assets.json
bench set-config -g server_script_enabled 1 --parse

bench new-site "$SITE" --db-host 127.0.0.1 --db-root-username root --db-root-password root \
	--mariadb-user-host-login-scope='%' --admin-password admin
bench --site "$SITE" set-config allow_tests 1 --parse
bench --site "$SITE" set-config mute_emails 1 --parse
for app in "${apps[@]}"; do
	bench --site "$SITE" install-app "$app"
done

bench --site "$SITE" execute frappe.desk.page.setup_wizard.setup_wizard.setup_complete --kwargs "{'args': {
	'language': 'English', 'country': 'Canada', 'timezone': 'America/Edmonton', 'currency': 'CAD',
	'full_name': 'Test Manager', 'email': 'manager@example.com', 'password': 'test',
	'company_name': 'Test Store', 'company_abbr': 'TS', 'chart_of_accounts': 'Standard',
	'fy_start_date': '$YEAR-01-01', 'fy_end_date': '$YEAR-12-31'}}"
# Some tests sell a few days back, which is last year in early January.
bench --site "$SITE" execute frappe.client.insert --kwargs "{'doc': {
	'doctype': 'Fiscal Year', 'year': '$LAST', 'year_start_date': '$LAST-01-01', 'year_end_date': '$LAST-12-31'}}"
