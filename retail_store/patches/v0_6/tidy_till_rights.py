from retail_store.pos.permissions import clear_unasked_export, grant_till_rights


def execute():
	clear_unasked_export()
	grant_till_rights(["Stock Settings"])
