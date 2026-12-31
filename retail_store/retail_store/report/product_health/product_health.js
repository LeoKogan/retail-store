frappe.query_reports["Product Health"] = {
	filters: [
		{
			fieldname: "check",
			label: __("Check"),
			fieldtype: "Select",
			options: ["", "negative", "disabled", "image", "price", "brand", "sku"],
		},
	],
};
