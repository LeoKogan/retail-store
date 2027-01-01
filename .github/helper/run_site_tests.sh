#!/bin/bash
# Run the test files that need a real site (the quick tests skip them), one at a time,
# because some replace parts of Frappe with fakes that must not reach the next file.
set -uo pipefail
cd "${BENCH_PATH:-$HOME/frappe-bench}"

failed=()
for file in $(grep -l 'needs a bench' apps/retail_store/retail_store/tests/test_*.py); do
	name=$(basename "$file" .py)
	echo "::group::$name"
	bench --site test_site run-tests --module "retail_store.tests.$name" || failed+=("$name")
	echo "::endgroup::"
done

if [ ${#failed[@]} -gt 0 ]; then
	echo "::error::Failed: ${failed[*]}"
	exit 1
fi
