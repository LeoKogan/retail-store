"""Create the staff notification types with their default roles and shared mailbox."""

from retail_store.staff_notifications import seed_defaults


def execute():
	seed_defaults()
