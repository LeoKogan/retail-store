"""Uppercase SKU rule for ERPNext Items (Leonardo, 2026-12-30).

Every product created in ERPNext gets its SKU (Item.item_code, which is also the
Item name) in CAPITAL letters. Only new Items are changed: existing Items keep
their code until a separate, approved rename. Item names (item_name) are not
changed.

Hooked from retail_store/hooks.py:

* ``before_insert`` runs before ``set_new_name``, so Item.autoname (which sets
  ``name = item_code``) sees the capital-letter code.
* ``validate`` runs after naming and catches codes that autoname creates itself:
  variant codes built from attribute abbreviations, and naming-series codes when
  Stock Settings names Items by series. The document is not in the database yet,
  so its name can still be changed safely.
"""

import frappe


def uppercase_sku(value):
	"""Return the SKU trimmed and in capital letters (empty string for None)."""
	return str(value or "").strip().upper()


def _uppercase_variant_code(doc):
	"""Build the variant code ERPNext would build, then store it in capitals.

	Mirrors erpnext Item.autoname: a variant without an item_code gets
	"<template>-<attribute abbreviations>". Setting item_code here makes autoname
	keep it (make_variant_item_code returns early when item_code is set).
	"""
	if doc.get("item_code") or not doc.get("variant_of"):
		return
	from erpnext.controllers.item_variant import make_variant_item_code

	template_item_name = frappe.db.get_value("Item", doc.variant_of, "item_name")
	make_variant_item_code(doc.variant_of, template_item_name, doc)


def before_insert(doc, method=None):
	"""Item.before_insert: capital letters before the Item is named."""
	_uppercase_variant_code(doc)
	if doc.get("item_code"):
		doc.item_code = uppercase_sku(doc.item_code)


def validate(doc, method=None):
	"""Item.validate: on new Items only, capital letters after naming."""
	if not doc.is_new():
		return
	if doc.get("item_code"):
		doc.item_code = uppercase_sku(doc.item_code)
	# autoname already set name = item_code; keep both identical.
	if doc.name and not str(doc.name).startswith("new-"):
		doc.name = uppercase_sku(doc.name)
	elif doc.get("item_code"):
		doc.name = doc.item_code
