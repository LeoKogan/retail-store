"""Product pictures for the catalog and the register."""

from __future__ import annotations

import frappe


def image_url(image: str | None) -> str | None:
	"""A picture address that is safe to show on the page, or None."""
	image = (image or "").strip()
	if image.startswith(("files/", "private/files/")):
		image = "/" + image
	if image.startswith(("/files/", "/private/files/", "/assets/", "https://")):
		return image
	return None


def get_images(items) -> dict[str, str | None]:
	"""{item: picture}. A variant without a picture shows its main product's."""
	templates = {item.variant_of for item in items if item.variant_of and not image_url(item.image)}
	shared = {}
	if templates:
		shared = dict(
			frappe.get_all("Item", filters={"name": ["in", list(templates)]}, fields=["name", "image"], as_list=True)
		)
	return {item.name: image_url(item.image) or image_url(shared.get(item.variant_of)) for item in items}


def get_images_of(item_codes) -> dict[str, str | None]:
	codes = list(set(item_codes))
	if not codes:
		return {}
	return get_images(
		frappe.get_all(
			"Item", filters={"name": ["in", codes]}, fields=["name", "image", "variant_of"], limit_page_length=0
		)
	)
