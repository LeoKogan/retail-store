frappe.query_reports["Product Health"] = {
	inlineFilters: false,
	filters: [
		{
			fieldname: "check",
			label: __("Check"),
			fieldtype: "Select",
			options: [
				{ value: "", label: "" },
				{ value: "negative", label: __("Negative stock") },
				{ value: "disabled", label: __("Disabled with stock") },
				{ value: "image", label: __("No picture") },
				{ value: "price", label: __("No selling price") },
				{ value: "brand", label: __("Brand differs from supplier") },
				{ value: "sku", label: __("SKU format (warning)") },
			],
		},
	],
};
