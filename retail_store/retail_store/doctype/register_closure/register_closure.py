import uuid

from frappe.model.document import Document


class RegisterClosure(Document):
	def before_insert(self):
		if not self.source_id:
			self.source_id = str(uuid.uuid4())

	def validate(self):
		if not self.source_id:
			self.source_id = str(uuid.uuid4())
