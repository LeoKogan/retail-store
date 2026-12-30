/**
 * Pay with store credit at the till, or refund a return to store credit.
 *
 * Store credit is a normal payment method on ERPNext's payment screen. This
 * adds the customer's balance under it and stops the cashier taking more than
 * the customer has. The server checks the same again on submit
 * (retail_store/store_credit.py).
 *
 * Patches erpnext.PointOfSale.Payment.
 */
(() => {
	const METHOD = "retail_store.store_credit.get_till_credit";

	retail_pos.on_bundle(() => {
		const proto = erpnext.PointOfSale.Payment.prototype;
		const standard_render = proto.render_payment_mode_dom;
		const standard_checkout = proto.checkout;
		const standard_auto_set = proto.auto_set_remaining_amount;

		const is_store_credit = (payment, mode) => {
			const credit = payment.store_credit;
			return !!credit && !!mode && mode.df.label === credit.mode_of_payment;
		};

		const row_of = (payment, label) =>
			(payment.events.get_frm().doc.payments || []).find((p) => p.mode_of_payment === label);

		const invoice_total = (doc) =>
			cint(frappe.sys_defaults.disable_rounded_total) ? doc.grand_total : doc.rounded_total || doc.grand_total;

		/** The most that can still be put on store credit for this sale. */
		const usable = (payment) => (payment.store_credit.walk_in ? 0 : flt(payment.store_credit.balance));

		function explain(payment, amount) {
			const { walk_in, balance } = payment.store_credit;
			const currency = payment.events.get_frm().doc.currency;
			let message;
			if (walk_in) message = __("Choose the customer first to use store credit.");
			else if (!balance) message = __("This customer has no store credit.");
			else if (amount) message = __("This customer has {0} in store credit.", [format_currency(balance, currency)]);
			if (message) frappe.show_alert({ message, indicator: "orange" });
		}

		proto.checkout = async function () {
			const { customer, pos_profile } = this.events.get_frm().doc;
			this.store_credit = null;
			try {
				if (customer && pos_profile) {
					const { message } = await frappe.call({
						method: METHOD,
						type: "GET",
						args: { customer, pos_profile },
					});
					if (message && message.mode_of_payment) this.store_credit = message;
				}
			} catch (e) {
				// The other payment methods must keep working; the server still checks.
				console.error("store credit balance failed", e);
			}
			return standard_checkout.apply(this, arguments);
		};

		proto.render_payment_mode_dom = function () {
			standard_render.apply(this, arguments);
			if (!this.store_credit) return;
			const doc = this.events.get_frm().doc;
			const { mode_of_payment, walk_in, balance } = this.store_credit;
			const slug = this.sanitize_mode_of_payment(mode_of_payment);
			const $tile = this.$payment_modes.find(`.mode-of-payment[data-mode="${slug}"]`);
			if (!$tile.length) return;

			const text = walk_in
				? __("Needs a customer")
				: __("Balance {0}", [format_currency(balance, doc.currency)]);
			$(`<div class="retail-store-credit-balance"></div>`).text(text).appendTo($tile);

			const control = this[`${slug}_control`];
			if (!control || doc.is_return) return;
			const standard_onchange = control.df.onchange;
			const payment = this;
			control.df.onchange = function () {
				const max = usable(payment);
				if (flt(this.value) > max) {
					explain(payment, this.value);
					this.set_value(max);
					return;
				}
				return standard_onchange.apply(this, arguments);
			};
		};

		proto.auto_set_remaining_amount = function () {
			const doc = this.events.get_frm().doc;
			const mode = this.selected_mode;
			if (!this.store_credit || !mode) return standard_auto_set.apply(this, arguments);

			if (doc.is_return) return move_refund(this, mode);
			if (!is_store_credit(this, mode)) return standard_auto_set.apply(this, arguments);

			const remaining = flt(invoice_total(doc) - doc.paid_amount, 2);
			if (mode.get_value() || remaining <= 0) return;
			const amount = Math.min(remaining, usable(this));
			if (amount > 0) mode.set_value(amount);
			else explain(this);
		};

		/**
		 * A return opens with the refund already on the original payment method.
		 * Choosing Store Credit moves all of it there, and choosing an empty
		 * method afterwards moves it back.
		 */
		async function move_refund(payment, mode) {
			const { mode_of_payment, walk_in } = payment.store_credit;
			const target = row_of(payment, mode.df.label);
			if (!target || flt(target.amount)) return;
			const doc = payment.events.get_frm().doc;
			const to_credit = target.mode_of_payment === mode_of_payment;
			if (to_credit && walk_in) {
				explain(payment);
				return;
			}
			const sources = doc.payments.filter(
				(p) => p !== target && flt(p.amount) && (to_credit || p.mode_of_payment === mode_of_payment)
			);
			const amount = flt(sources.reduce((sum, p) => sum + flt(p.amount), 0), 2);
			if (!amount) return;
			for (const p of sources) await frappe.model.set_value(p.doctype, p.name, "amount", 0);
			await frappe.model.set_value(target.doctype, target.name, "amount", amount);
			payment.render_payment_mode_dom();
			payment.update_totals_section(doc);
		}
	});
})();
