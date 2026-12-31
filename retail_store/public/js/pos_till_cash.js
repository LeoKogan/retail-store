/**
 * Till cash management (Cash In / Cash Out) on the ERPNext v16 POS page.
 *
 * Adds a "Cash In / Out" button and menu item to /desk/point-of-sale for
 * Store Manager, Sales Store Manager, System Manager, and Administrator.
 * Each movement requires an open POS Opening Entry, creates and submits a
 * Till Cash Movement (which posts a Cash Entry Journal Entry), and is
 * included in the register's expected cash at close.
 *
 * Server side: retail_store/pos/till_cash.py
 */
(() => {
	const API = "retail_store.pos.till_cash.";
	const ALLOWED_ROLES = ["Store Manager", "Sales Store Manager", "System Manager"];

	const esc = (v) => frappe.utils.escape_html(v == null ? "" : String(v));
	const money = (v, currency) => format_currency(flt(v), currency);

	function can_manage_till_cash() {
		return frappe.session.user === "Administrator" || frappe.user.has_role(ALLOWED_ROLES);
	}

	function render_shift_movements(context) {
		const list = context.movements || [];
		if (!list.length) {
			return `<p class="text-muted small">${__("No cash movements recorded on this register yet.")}</p>`;
		}
		const cur = context.currency;
		const rows = list
			.map((m) => {
				const sign = m.direction === "In" ? "+" : "-";
				const cls = m.direction === "In" ? "text-success" : "text-danger";
				return `<tr>
					<td>${esc(m.name)}</td>
					<td>${esc(m.reason)}</td>
					<td class="text-right ${cls}">${sign}${money(m.amount, cur)}</td>
					<td>${esc(m.posted_by)}</td>
				</tr>`;
			})
			.join("");
		const net = flt(context.net_movement, 2);
		const netSign = net >= 0 ? "+" : "-";
		return `
			<div class="small" style="margin-bottom: 10px;">
				<div class="text-muted" style="margin-bottom: 4px;">
					${context.blind_cash_count ? __("Movements this shift") : __("Movements this shift (net {0})", [`<b>${netSign}${money(Math.abs(net), cur)}</b>`])}
				</div>
				<table class="table table-bordered table-condensed" style="margin-bottom: 0;">
					<thead><tr>
						<th>${__("Movement")}</th>
						<th>${__("Reason")}</th>
						<th class="text-right">${__("Amount")}</th>
						<th>${__("By")}</th>
					</tr></thead>
					<tbody>${rows}</tbody>
				</table>
			</div>`;
	}

	async function open_till_cash_dialog(controller) {
		if (!controller || !controller.pos_opening) {
			frappe.msgprint({
				title: __("Register not open"),
				message: __("No register is open. Open a register before recording a cash movement."),
				indicator: "orange",
			});
			return;
		}

		const res = await frappe.call({
			method: API + "get_till_cash_context",
			args: { pos_opening_entry: controller.pos_opening },
			freeze: true,
		});
		const context = res.message;
		if (!context) return;

		const reason_map = {};
		(context.reasons || []).forEach((r) => {
			reason_map[r.name] = r;
		});

		const dialog = new frappe.ui.Dialog({
			title: __("Till Cash In / Out"),
			fields: [
				{
					fieldtype: "HTML",
					fieldname: "header",
					options: `<div style="margin-bottom: 8px;">
						<b>${esc(context.pos_profile)}</b> &middot; ${esc(context.pos_opening_entry)}
						${context.cash_account ? `<div class="text-muted small">${__("Till Cash Account")}: ${esc(context.cash_account)}</div>` : ""}
					</div>${render_shift_movements(context)}`,
				},
				{
					fieldname: "direction",
					fieldtype: "Select",
					label: __("Direction"),
					options: "Out\nIn",
					default: "Out",
					reqd: 1,
					onchange() {
						const dir = dialog.get_value("direction");
						const current = dialog.get_value("reason");
						if (current && reason_map[current] && reason_map[current].direction !== dir) {
							dialog.set_value("reason", "");
							dialog.set_value("contra_account", "");
							sync_reason_state();
						}
					},
				},
				{
					fieldname: "amount",
					fieldtype: "Currency",
					label: __("Amount"),
					options: context.currency,
					reqd: 1,
				},
				{
					fieldname: "reason",
					fieldtype: "Link",
					label: __("Reason"),
					options: "Till Cash Reason",
					reqd: 1,
					get_query() {
						return {
							filters: {
								direction: dialog.get_value("direction") || "Out",
								enabled: 1,
							},
						};
					},
					onchange() {
						sync_reason_state(true);
					},
				},
				{
					fieldname: "contra_account",
					fieldtype: "Link",
					label: __("Contra Account"),
					options: "Account",
					description: __("Defaults from the selected reason. You can choose a different ledger account if needed."),
					get_query() {
						return {
							filters: {
								company: context.company,
								is_group: 0,
							},
						};
					},
				},
				{
					fieldname: "note",
					fieldtype: "Small Text",
					label: __("Note"),
				},
				{
					fieldname: "receipt_attachment",
					fieldtype: "Attach",
					label: __("Receipt Attachment"),
				},
			],
			primary_action_label: __("Record Movement"),
			primary_action: async (values) => {
				if (flt(values.amount) <= 0) {
					frappe.msgprint(__("Amount must be greater than zero."));
					return;
				}
				const reason_meta = reason_map[values.reason];
				if (reason_meta && reason_meta.requires_note && !(values.note || "").trim()) {
					frappe.msgprint(__("Enter a note explaining this cash movement."));
					return;
				}
				let receipt_filename = null;
				let receipt_content = null;
				if (values.receipt_attachment) {
					try {
						const fileResponse = await fetch(values.receipt_attachment, { credentials: "same-origin" });
						if (!fileResponse.ok) throw new Error("Attachment unavailable");
						const blob = await fileResponse.blob();
						receipt_content = await new Promise((resolve, reject) => {
							const reader = new FileReader();
							reader.onload = () => resolve(String(reader.result).split(",")[1] || "");
							reader.onerror = reject;
							reader.readAsDataURL(blob);
						});
						receipt_filename = decodeURIComponent(String(values.receipt_attachment).split("?")[0].split("/").pop());
					} catch (e) {
						frappe.msgprint(__("The receipt attachment could not be read. Attach it again."));
						return;
					}
				}
				if (reason_meta && (reason_meta.requires_note_or_receipt || values.reason === "Petty cash expense")
					&& !(values.note || "").trim() && !receipt_content) {
					frappe.msgprint(__("Add a note or attach a receipt for {0}.", [esc(values.reason)]));
					return;
				}

				const r = await frappe.call({
					method: API + "record_till_cash_movement",
					args: {
						pos_opening_entry: controller.pos_opening,
						direction: values.direction,
						amount: flt(values.amount, 2),
						reason: values.reason,
						note: values.note || "",
						contra_account: values.contra_account,
						receipt_filename: receipt_filename,
						receipt_content: receipt_content,
					},
					freeze: true,
					freeze_message: __("Recording cash movement..."),
				});
				if (r.exc || !r.message) return;

				const m = r.message;
				dialog.hide();
				frappe.show_alert({
					message: __("Recorded {0} ({1} {2}) &middot; JE {3}", [
						esc(m.name),
						esc(m.direction),
						money(m.amount, m.currency || context.currency),
						esc(m.journal_entry || ""),
					]),
					indicator: "green",
				});
			},
			secondary_action_label: __("Cancel"),
			secondary_action: () => dialog.hide(),
		});

		function sync_reason_state(fill_contra = false) {
			const name = dialog.get_value("reason");
			const meta = name ? reason_map[name] : null;
			const note_required = Boolean(meta && meta.requires_note);
			dialog.set_df_property("note", "reqd", note_required ? 1 : 0);
			dialog.set_df_property(
				"note",
				"label",
				note_required ? __("Note (required)") : __("Note")
			);
			if (fill_contra && meta) {
				dialog.set_value("contra_account", meta.default_contra_account || "");
			}
		}

		dialog.show();
	}

	retail_pos.on_bundle(() => {
		const proto = erpnext.PointOfSale.Controller.prototype;
		const standard_btns = proto.prepare_btns;
		const standard_menu = proto.prepare_menu;

		proto.prepare_btns = function () {
			standard_btns.call(this);
			if (can_manage_till_cash()) {
				this.page.add_inner_button(__("Cash In / Out"), () => open_till_cash_dialog(this));
			}
		};

		proto.prepare_menu = function () {
			standard_menu.call(this);
			if (can_manage_till_cash()) {
				this.page.add_menu_item(__("Cash In / Out"), () => open_till_cash_dialog(this));
			}
		};
	});
})();
