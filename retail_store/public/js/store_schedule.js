// Hours, colours and the calendar text are set on the server, in store_schedule.py.
frappe.ui.form.on('Store Schedule', {
  setup(frm) {
    frm.set_query('employee', () => ({
      filters: [['Store Employee Info', 'employee_status', '=', 'Active']],
    }));
  },

  refresh(frm) {
    if (frm.is_new()) {
      retail_schedule_set_defaults(frm);
      return;
    }
    const publish = !frm.doc.published;
    frm.add_custom_button(publish ? __('Publish Shift') : __('Unpublish Shift'), () => {
      frm.set_value('published', publish ? 1 : 0).then(() => frm.save());
    });
  },

  validate(frm) {
    if (!frm.doc.time_in || !frm.doc.time_out) return;
    if (String(frm.doc.time_in).slice(0, 10) !== String(frm.doc.time_out).slice(0, 10)) {
      frappe.msgprint(__('Time In and Time Out must be on the same day.'));
      frappe.validated = false;
    }
  },

  time_in(frm) {
    if (!frm.doc.time_in) return;
    const day = String(frm.doc.time_in).slice(0, 10);
    if (!frm.doc.time_out) {
      frm.set_value('time_out', day + ' 17:00:00');
    } else if (String(frm.doc.time_out).slice(0, 10) !== day) {
      // Moving a shift to another day keeps its end time.
      frm.set_value('time_out', day + String(frm.doc.time_out).slice(10));
    }
  },
});

function retail_schedule_set_defaults(frm) {
  if (!frm.doc.time_in) {
    frm.set_value('time_in', frappe.datetime.get_today() + ' 09:00:00');
  }
  if (!frm.doc.role) {
    frappe.db.get_list('Store Roles', { fields: ['name'], order_by: 'creation asc', limit: 100 }).then((roles) => {
      if (!roles.length || frm.doc.role) return;
      const preferred = roles.find((r) => r.name === 'Sales Associate');
      frm.set_value('role', (preferred || roles[0]).name);
    });
  }
}
