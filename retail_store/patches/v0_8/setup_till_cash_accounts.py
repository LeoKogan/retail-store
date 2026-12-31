"""Create approved till cash accounts, fill blank reason mappings, and split the old deposit reason."""


def execute():
    from retail_store.till_cash_setup import setup_all_till_cash

    setup_all_till_cash()
