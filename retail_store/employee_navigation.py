"""Hide desk navigation that store employees do not need.

This only changes what the current user's desk shows. Roles and document permissions
stay as they are, so POS, staff pages, self-service, timesheets and chat keep working.
"""

import frappe

EMPLOYEE_ROLES = {"Store Associate", "Sales Associate"}
PRIVILEGED_ROLES = {"Store Manager", "Sales Store Manager", "System Manager"}

# Sidebar or workspace -> the ERPNext module it belongs to.
HIDDEN_ENTRIES = {
	"Manufacturing": "Manufacturing",
	"Projects": "Projects",
	"Assets": "Assets",
	"Quality": "Quality Management",
}
HIDDEN_MODULES = set(HIDDEN_ENTRIES.values())


def is_restricted_employee():
	user = frappe.session.user
	if user in ("Administrator", "Guest", None, ""):
		return False
	roles = set(frappe.get_roles(user))
	return bool(roles & EMPLOYEE_ROLES) and not roles & PRIVILEGED_ROLES


def extend_bootinfo(bootinfo):
	if not is_restricted_employee():
		return

	hidden = set(HIDDEN_ENTRIES)
	# A sidebar can be renamed; hide it by its module as well.
	for name, sidebar in (bootinfo.get("module_sidebars") or {}).items():
		if (
			sidebar
			and sidebar.get("module") in HIDDEN_MODULES
			and name != "Private"
			and not sidebar.get("for_user")
		):
			hidden.add(name)

	def hidden_entry(row):
		return (
			row.get("link_type") in ("Sidebar", "Workspace", "Workspace Sidebar")
			and row.get("link_to") in hidden
		)

	if bootinfo.get("dock"):
		bootinfo.dock = {
			app: [row for row in rows if not hidden_entry(row)]
			for app, rows in bootinfo.dock.items()
		}

	if bootinfo.get("app_data"):
		apps = []
		for app in bootinfo.app_data:
			app = dict(app)
			if app.get("dock"):
				app["dock"] = [row for row in app["dock"] if not hidden_entry(row)]
			if app.get("workspaces"):
				app["workspaces"] = [w for w in app["workspaces"] if w not in hidden]
			apps.append(app)
		bootinfo.app_data = apps

	# Newer desks keep module sidebars for routing (Timesheet is also in HRMS).
	# Earlier v16 desks navigate through workspace sidebars and desktop icons.
	if bootinfo.get("workspace_sidebar_item"):
		legacy = {}
		for key, sidebar in bootinfo.workspace_sidebar_item.items():
			if sidebar and not sidebar.get("for_user") and (
				sidebar.get("module") in HIDDEN_MODULES
				or (key in {h.lower() for h in HIDDEN_ENTRIES} and sidebar.get("app") == "erpnext")
			):
				continue
			legacy[key] = sidebar
		bootinfo.workspace_sidebar_item = legacy

	if bootinfo.get("desktop_icons"):
		bootinfo.desktop_icons = [
			icon
			for icon in bootinfo.desktop_icons
			if icon.get("icon_type") == "App"
			or not (
				hidden_entry(icon)
				or icon.get("module") in HIDDEN_MODULES
				or icon.get("sidebar") in hidden
			)
		]

	bootinfo.retail_store_hidden_navigation = sorted(hidden)
