"""Fill in the till's discount limits where the first patch left them empty.

allow_till_discounts_by_role read a limit that was never saved as 0 and skipped it,
so the till refused every discount. A saved limit is kept, also when it is 0.
"""

from retail_store.patches.v0_6.allow_till_discounts_by_role import set_default_limits


def execute():
	set_default_limits()
