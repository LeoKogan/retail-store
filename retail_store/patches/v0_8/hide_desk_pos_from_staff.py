from retail_store.pos.permissions import hide_desk_pos, till_roles


def execute():
	hide_desk_pos(till_roles())
