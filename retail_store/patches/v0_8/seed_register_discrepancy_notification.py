"""Create the Register Discrepancy notification type on existing sites."""

from retail_store.staff_notifications import seed_defaults


def execute():
	seed_defaults()
