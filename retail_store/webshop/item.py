"""Compatibility for ERPNext Item validation when Frappe has no previous snapshot."""


class ItemPreviousVersionMixin:
	"""Extend Item through extend_doctype_class, keeping webshop's WebshopItem controller."""

	def _ensure_item_previous_version(self):
		# Frappe loads this during a normal save, but loading or constructing an Item
		# does not set it. ERPNext v16 Item.validate reads the attribute directly.
		if not hasattr(self, "_doc_before_save"):
			if self.is_new() or not self.name:
				self._doc_before_save = None
			else:
				# Load the stored Item so ERPNext still enforces checks against it.
				self.load_doc_before_save()

	def validate(self, *args, **kwargs):
		self._ensure_item_previous_version()
		return super().validate(*args, **kwargs)

	def on_update(self, *args, **kwargs):
		self._ensure_item_previous_version()
		return super().on_update(*args, **kwargs)
