// Keep the hidden module icons hidden if an employee rearranges their own dock.
frappe.provide("retail_store");

retail_store.hide_employee_navigation = function () {
	const hidden = new Set((frappe.boot && frappe.boot.retail_store_hidden_navigation) || []);
	const Sidebar = frappe.ui && frappe.ui.Sidebar;
	if (!hidden.size || !Sidebar || !Sidebar.prototype.collect_dock_entries) return;
	const proto = Sidebar.prototype;
	if (proto.retail_store_navigation_wrapped) return;

	const original = proto.collect_dock_entries;
	proto.collect_dock_entries = function (app) {
		return original.call(this, app).filter(
			(entry) =>
				!(
					(entry.link_type === "Sidebar" || entry.link_type === "Workspace") &&
					(hidden.has(entry.link_to) || hidden.has(entry.module))
				)
		);
	};
	proto.retail_store_navigation_wrapped = true;
	if (frappe.app && frappe.app.sidebar && frappe.app.sidebar.refresh_dock) {
		frappe.app.sidebar.refresh_dock();
	}
};

$(document).on("app_ready", retail_store.hide_employee_navigation);
