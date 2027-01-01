"""retail_store takes over the External POS ID-link fields from temp_mig.

Creates any missing ID-link Custom Field with the same fieldname (existing data is
adopted, not duplicated) and sets module = "Retail Store" on the existing records, so
uninstalling the temporary migration app temp_mig does not delete them.
Idempotent: see retail_store/external_pos_id_link.py.
"""


def execute():
	from retail_store.external_pos_id_link import setup_id_link_fields

	setup_id_link_fields()
