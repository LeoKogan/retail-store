/**
 * Open and close the POS register by counting bills and coins.
 *
 * Replaces two methods on ERPNext's POS Controller:
 *   create_opening_voucher: ERPNext's "type an opening amount per payment
 *                           method" dialog becomes a bill/coin count.
 *   close_pos:              instead of jumping to the POS Closing Entry form,
 *                           the cashier counts the drawer blind, then sees
 *                           expected / counted / over-short.
 * Both still end in ERPNext's standard POS Opening Entry and POS Closing
 * Entry (see retail_store/pos/cash.py). Managers keep the standard closing form in
 * the menu ("Close via Closing Entry form").
 *
 * Rollback: remove this file from page_js in retail_store/hooks.py and run
 *   bench build --app retail_store && bench --site <site> clear-cache
 */
(() => {
	const API = "retail_store.pos.cash.";
	const PROFILE_KEY = "retail_pos_last_profile";

	const esc = (v) => frappe.utils.escape_html(v == null ? "" : String(v));
	const money = (v, currency) => format_currency(flt(v), currency);

	/** A grid of bill and coin counters for one cash payment method. */
	class CashCounter {
		constructor($parent, { mode, denominations, currency, onchange }) {
			this.mode = mode;
			this.denominations = denominations || [];
			this.currency = currency;
			this.onchange = onchange || (() => {});
			this.counts = {};
			this.$el = $(`<div class="rcc-counter" data-mode="${esc(mode)}"></div>`).appendTo($parent);
			this.render();
		}

		render() {
			const row = (d) => `
				<div class="rcc-row" data-key="${esc(d.key)}">
					<span class="rcc-label">${esc(d.label)}</span>
					<button type="button" class="btn btn-default rcc-step" data-step="-1" tabindex="-1"
						aria-label="${esc(__("One less {0}", [d.label]))}">&minus;</button>
					<input type="text" inputmode="numeric" pattern="[0-9]*" autocomplete="off"
						class="form-control rcc-count" placeholder="0"
						aria-label="${esc(__("Number of {0}", [d.label]))}">
					<button type="button" class="btn btn-default rcc-step" data-step="1" tabindex="-1"
						aria-label="${esc(__("One more {0}", [d.label]))}">+</button>
					<span class="rcc-amount">${money(0, this.currency)}</span>
				</div>`;
			const bills = this.denominations.filter((d) => d.kind === "bill");
			const coins = this.denominations.filter((d) => d.kind !== "bill");
			this.$el.html(`
				<div class="rcc-title">${esc(this.mode)}</div>
				<div class="rcc-columns">
					<div class="rcc-col"><div class="rcc-col-head">${__("Bills")}</div>${bills.map(row).join("")}</div>
					<div class="rcc-col"><div class="rcc-col-head">${__("Coins")}</div>${coins.map(row).join("")}</div>
				</div>
				<div class="rcc-total">
					<span>${esc(__("Counted {0}", [this.mode]))}</span>
					<span class="rcc-total-value">${money(0, this.currency)}</span>
				</div>`);
			this.bind();
		}

		bind() {
			const me = this;
			this.$el.on("input", ".rcc-count", function () {
				const clean = this.value.replace(/\D/g, "").slice(0, 5);
				if (clean !== this.value) this.value = clean;
				me.set($(this).closest(".rcc-row").data("key"), clean);
			});
			this.$el.on("click", ".rcc-step", function () {
				const $row = $(this).closest(".rcc-row");
				const $input = $row.find(".rcc-count");
				const next = Math.max(0, cint($input.val()) + cint($(this).data("step")));
				$input.val(next ? String(next) : "");
				me.set($row.data("key"), next);
			});
			// Enter moves down the list, so the cashier can count without the mouse.
			this.$el.on("keydown", ".rcc-count", function (e) {
				if (e.key !== "Enter") return;
				e.preventDefault();
				const inputs = $(this).closest(".modal").find(".rcc-count, .rcc-next-field").toArray();
				const next = inputs[inputs.indexOf(this) + 1];
				if (next) next.focus();
			});
		}

		set(key, value) {
			const count = cint(value);
			if (count) this.counts[String(key)] = count;
			else delete this.counts[String(key)];
			const d = this.denominations.find((x) => String(x.key) === String(key));
			this.$el
				.find(`.rcc-row[data-key="${CSS.escape(String(key))}"] .rcc-amount`)
				.text(money(d ? d.value * count : 0, this.currency));
			this.$el.find(".rcc-total-value").text(money(this.total(), this.currency));
			this.onchange();
		}

		total() {
			// Cents, like the server, so the preview matches what gets saved.
			let cents = 0;
			this.denominations.forEach((d) => {
				cents += Math.round(d.value * 100) * (this.counts[String(d.key)] || 0);
			});
			return cents / 100;
		}

		focus() {
			this.$el.find(".rcc-count").first().trigger("focus");
		}
	}

	/** One typed amount: cash in a currency with no denomination list, or card totals. */
	class AmountBox {
		constructor($parent, { mode, currency, label, placeholder, onchange }) {
			this.mode = mode;
			this.currency = currency;
			this.onchange = onchange || (() => {});
			this.$el = $(`
				<label class="rcc-amount-box">
					<span class="rcc-amount-label">${esc(label)}</span>
					<input type="text" inputmode="decimal" autocomplete="off"
						class="form-control rcc-next-field" placeholder="${esc(placeholder || "0.00")}">
				</label>`).appendTo($parent);
			this.$input = this.$el.find("input");
			this.$input.on("input", () => {
				const clean = this.$input.val().replace(/[^\d.]/g, "");
				if (clean !== this.$input.val()) this.$input.val(clean);
				this.onchange();
			});
		}
		is_blank() {
			return this.$input.val().trim() === "";
		}
		total() {
			return flt(this.$input.val(), 2);
		}
		focus() {
			this.$input.trigger("focus");
		}
	}

	/** Draws counters for every cash mode and amount boxes for the rest. */
	function render_count_area($area, context, { closing, onchange }) {
		$area.empty();
		const cash = [];
		const other = [];
		const cash_modes = context.modes.filter((m) => m.is_cash);
		const $cash = $(`<div class="rcc-cash"></div>`).appendTo($area);

		if (!cash_modes.length) {
			$cash.html(
				`<div class="rcc-empty">${__(
					"This POS Profile has no payment method of type Cash, so there is no drawer to count."
				)}</div>`
			);
		}
		cash_modes.forEach((m) => {
			if (context.denominations.length) {
				cash.push(
					new CashCounter($cash, {
						mode: m.mode_of_payment,
						denominations: context.denominations,
						currency: context.currency,
						onchange,
					})
				);
			} else {
				cash.push(
					new AmountBox($cash, {
						mode: m.mode_of_payment,
						currency: context.currency,
						label: __("{0} counted", [m.mode_of_payment]),
						onchange,
					})
				);
			}
		});

		const other_modes = context.modes.filter((m) => !m.is_cash);
		if (closing && other_modes.length) {
			const $other = $(`
				<div class="rcc-other">
					<div class="rcc-col-head">${__("Card and other payments")}</div>
					<div class="rcc-help">${__(
						"Type the total from the card terminal's end-of-day report. Leave blank to accept the system total."
					)}</div>
				</div>`).appendTo($area);
			other_modes.forEach((m) => {
				other.push(
					new AmountBox($other, {
						mode: m.mode_of_payment,
						currency: context.currency,
						label: m.mode_of_payment,
						placeholder: __("System total"),
						onchange,
					})
				);
			});
		}

		return {
			cash,
			other,
			payload() {
				const cash_counts = {};
				const cash_amounts = {};
				cash.forEach((c) => {
					if (c instanceof CashCounter) cash_counts[c.mode] = c.counts;
					else cash_amounts[c.mode] = c.total();
				});
				const other_amounts = {};
				other.forEach((o) => {
					if (!o.is_blank()) other_amounts[o.mode] = o.total();
				});
				return { cash_counts, cash_amounts, other_amounts };
			},
			cash_total() {
				return cash.reduce((sum, c) => sum + c.total(), 0);
			},
			focus() {
				(cash[0] || other[0])?.focus();
			},
		};
	}

	function open_register_dialog(controller) {
		let area = null;
		let context = null;

		const dialog = new frappe.ui.Dialog({
			title: __("Open Register"),
			size: "large",
			static: true,
			fields: [
				{
					fieldtype: "Link",
					label: __("Company"),
					options: "Company",
					fieldname: "company",
					default: frappe.defaults.get_default("company"),
					reqd: 1,
					onchange: () => load_profiles(),
				},
				{ fieldtype: "Column Break" },
				{
					fieldtype: "Link",
					label: __("Register (POS Profile)"),
					options: "POS Profile",
					fieldname: "pos_profile",
					reqd: 1,
					get_query: () => ({
						query: "erpnext.accounts.doctype.pos_profile.pos_profile.pos_profile_query",
						filters: { company: dialog.get_value("company") },
					}),
					onchange: () => load_context(),
				},
				{ fieldtype: "Section Break" },
				{
					fieldtype: "HTML",
					fieldname: "intro",
					options: `<div class="rcc-intro">${__(
						"Count the float in the drawer. Type how many of each bill and coin, or tap + and −."
					)}</div>`,
				},
				{ fieldtype: "HTML", fieldname: "count_area" },
			],
			primary_action_label: __("Open Register"),
			primary_action: () => submit(),
			secondary_action_label: __("Go Back"),
			secondary_action: () => {
				dialog.hide();
				if (frappe.get_prev_route().length) window.history.back();
				else frappe.set_route("selling");
			},
		});
		dialog.$wrapper.addClass("retail-register-dialog");
		const $area = dialog.fields_dict.count_area.$wrapper;
		const set_button = () => {
			if (!area) return;
			const total = area.cash_total();
			dialog.set_primary_action(
				total
					? __("Open Register with {0}", [money(total, context.currency)])
					: __("Open Register"),
				() => submit()
			);
		};

		async function load_profiles() {
			const company = dialog.get_value("company");
			if (!company) return;
			const r = await frappe.call({ method: API + "list_pos_profiles", args: { company } });
			const profiles = r.message || [];
			let pick = null;
			try {
				pick = localStorage.getItem(PROFILE_KEY);
			} catch (e) {
				/* ignore */
			}
			if (!profiles.includes(pick)) pick = profiles.length === 1 ? profiles[0] : null;
			if (pick && dialog.get_value("pos_profile") !== pick) {
				dialog.set_value("pos_profile", pick);
			}
		}

		async function load_context() {
			const pos_profile = dialog.get_value("pos_profile");
			area = null;
			context = null;
			$area.empty();
			if (!pos_profile) return;
			const r = await frappe.call({ method: API + "get_register_context", args: { pos_profile } });
			if (dialog.get_value("pos_profile") !== pos_profile) return;
			context = r.message;
			area = render_count_area($area, context, { closing: false, onchange: set_button });
			set_button();
			area.focus();
		}

		async function submit() {
			const { company, pos_profile } = dialog.get_values() || {};
			if (!company || !pos_profile || !area) return;
			const total = area.cash_total();
			if (area.cash.length && !total) {
				const ok = await new Promise((resolve) =>
					frappe.confirm(__("Open the register with an empty cash drawer?"), () => resolve(true), () =>
						resolve(false)
					)
				);
				if (!ok) return;
			}
			const { cash_counts, cash_amounts } = area.payload();
			const r = await frappe.call({
				method: API + "open_register",
				args: { company, pos_profile, cash_counts, cash_amounts },
				freeze: true,
				freeze_message: __("Opening register..."),
			});
			if (r.exc || !r.message) return;
			try {
				localStorage.setItem(PROFILE_KEY, pos_profile);
			} catch (e) {
				/* ignore */
			}
			dialog.hide();
			frappe.show_alert({
				message: __("Register opened with {0} in the drawer", [money(total, context.currency)]),
				indicator: "green",
			});
			controller.prepare_app_defaults(r.message);
		}

		dialog.show();
		load_profiles();
	}

	async function close_register_dialog(controller) {
		const r = await frappe.call({
			method: API + "get_closing_context",
			args: { pos_opening_entry: controller.pos_opening },
			freeze: true,
		});
		const context = r.message;
		if (!context) return;

		const dialog = new frappe.ui.Dialog({
			title: __("Close Register"),
			size: "large",
			fields: [
				{
					fieldtype: "HTML",
					fieldname: "intro",
					options: `<div class="rcc-intro">
						<div><b>${esc(context.pos_profile)}</b> &middot; ${esc(
							__("opened {0}", [frappe.datetime.str_to_user(context.period_start_date)])
						)}</div>
						<div>${__(
							"Count everything in the drawer, including the float. You will see what the system expected after you close."
						)}</div>
					</div>`,
				},
				{ fieldtype: "HTML", fieldname: "count_area" },
				{
					fieldtype: "Small Text",
					fieldname: "notes",
					label: __("Note (optional)"),
					description: __("For example: paid $20 out for supplies."),
				},
			],
			primary_action_label: __("Close Register"),
			primary_action: () => submit(),
			secondary_action_label: __("Cancel"),
			secondary_action: () => dialog.hide(),
		});
		dialog.$wrapper.addClass("retail-register-dialog");
		const area = render_count_area(dialog.fields_dict.count_area.$wrapper, context, {
			closing: true,
			onchange: () => {},
		});

		async function submit() {
			const total = area.cash_total();
			const ok = await new Promise((resolve) =>
				frappe.confirm(
					area.cash.length
						? __("Close the register with {0} counted cash?", [money(total, context.currency)])
						: __("Close the register?"),
					() => resolve(true),
					() => resolve(false)
				)
			);
			if (!ok) return;

			const { cash_counts, cash_amounts, other_amounts } = area.payload();
			const notes = dialog.get_value("notes") || "";
			// ERPNext shows "POS Closed, refresh" when the closing entry is
			// submitted; we show our own summary instead.
			const channel = `poe_${controller.pos_opening}`;
			frappe.realtime.off(channel);
			let res;
			try {
				res = await frappe.call({
					method: API + "close_register",
					args: {
						pos_opening_entry: controller.pos_opening,
						cash_counts,
						cash_amounts,
						other_amounts,
						notes,
					},
					freeze: true,
					freeze_message: __("Closing register..."),
				});
			} catch (e) {
				res = null;
			}
			if (!res || res.exc || !res.message) {
				controller.setup_listener_for_pos_closing();
				return;
			}
			dialog.hide();
			show_close_summary(res.message);
		}

		dialog.show();
		setTimeout(() => area.focus(), 300);
	}

	function show_close_summary(result) {
		const cur = result.currency;
		const diff_cell = (v) => {
			const d = flt(v, 2);
			if (!d) return `<span class="rcc-ok">${__("Balanced")}</span>`;
			const cls = d < 0 ? "rcc-short" : "rcc-over";
			const word = d < 0 ? __("Short") : __("Over");
			return `<span class="${cls}">${word} ${money(Math.abs(d), cur)}</span>`;
		};
		const rows = result.rows
			.map(
				(r) => `<tr>
					<td>${esc(r.mode_of_payment)}</td>
					<td class="text-right">${money(r.expected_amount, cur)}</td>
					<td class="text-right">${money(r.closing_amount, cur)}</td>
					<td class="text-right">${diff_cell(r.difference)}</td>
				</tr>`
			)
			.join("");
		const till_cash_html = result.till_cash_movements_summary
			? `<p class="text-muted">${__("Till cash movements")}:<br>${result.till_cash_movements_summary
					.split("\n")
					.map((line) => esc(line))
					.join("<br>")}</p>`
			: "";
		const queued =
			result.status === "Queued"
				? `<p class="text-muted">${__(
						"Invoices are being merged in the background. The closing entry finishes on its own."
				  )}</p>`
				: "";

		const d = new frappe.ui.Dialog({
			title: __("Register Closed"),
			size: "large",
			static: true,
			fields: [
				{
					fieldtype: "HTML",
					fieldname: "summary",
					options: `
						<div class="rcc-summary">
							<p>${__("Sales this session: {0}", [`<b>${money(result.grand_total, cur)}</b>`])}</p>
							<table class="table table-bordered">
								<thead><tr>
									<th>${__("Payment")}</th>
									<th class="text-right">${__("Expected")}</th>
									<th class="text-right">${__("Counted")}</th>
									<th class="text-right">${__("Over / Short")}</th>
								</tr></thead>
								<tbody>${rows}</tbody>
							</table>
							${till_cash_html}
							${queued}
							<p><a href="/app/pos-closing-entry/${encodeURIComponent(result.pos_closing_entry)}">
								${__("View closing entry {0}", [esc(result.pos_closing_entry)])}</a></p>
						</div>`,
				},
			],
			primary_action_label: __("Done"),
			primary_action: () => {
				d.hide();
				window.location.reload();
			},
		});
		d.$wrapper.addClass("retail-register-dialog");
		d.show();
	}

	retail_pos.on_bundle(() => {
		const proto = erpnext.PointOfSale.Controller.prototype;
		const standard_close = proto.close_pos;
		const standard_menu = proto.prepare_menu;

		proto.create_opening_voucher = function () {
			open_register_dialog(this);
		};

		proto.close_pos = function () {
			if (!this.$components_wrapper || !this.$components_wrapper.is(":visible")) return;
			close_register_dialog(this);
		};

		// ERPNext reads the Account record for its currency. Store staff may only
		// select accounts, because reading them also shows their balances.
		const standard_frm = proto.get_new_frm;
		proto.get_new_frm = function () {
			const frm = standard_frm.apply(this, arguments);
			if (!frappe.model.can_read("Account") && !frm.cscript.__retail_debit_to) {
				frm.cscript.__retail_debit_to = true;
				frm.cscript.debit_to = async () => {
					const account = frm.doc.debit_to;
					if (!account) return;
					const { message } = await frappe.call({
						method: "retail_store.pos.permissions.get_account_currency",
						type: "GET",
						args: { pos_profile: this.pos_profile, account },
					});
					if (!message) return;
					frm.set_value("party_account_currency", message);
					frm.cscript.set_dynamic_labels?.();
				};
			}
			return frm;
		};

		proto.prepare_menu = function () {
			standard_menu.call(this);
			if (frappe.user.has_role(["Accounts Manager", "System Manager"])) {
				this.page.add_menu_item(__("Close via Closing Entry form"), standard_close.bind(this));
			}
		};
	});
})();
