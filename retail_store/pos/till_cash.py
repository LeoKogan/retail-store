"""Till cash management (Cash In / Cash Out) for the ERPNext v16 POS.

Everyone who works at the till can record till cash movements. Every movement requires an open POS
Opening Entry, posts a Cash Entry Journal Entry on submit, cancels that Journal
Entry on cancel, and adjusts the Cash row's expected_amount on the POS Closing
Entry so the closing count balances.
"""

from __future__ import annotations

import frappe
from frappe import _
from frappe.utils import cint, flt, nowtime, today


def can_manage_till_cash(user: str | None = None) -> bool:
	"""Everyone who works at the till. Not every signed-in user: consignors sign in too."""
	from retail_store.pos.access import TILL_ROLES

	user = user or frappe.session.user
	if user == "Administrator":
		return True
	return bool(set(frappe.get_roles(user)).intersection(TILL_ROLES))


def check_manager_role(user: str | None = None) -> None:
	"""Server-side role guard for all till cash operations."""
	if not can_manage_till_cash(user):
		frappe.throw(
			_("Only store staff can record till cash movements."),
			exc=frappe.PermissionError,
			title=_("Not permitted"),
		)


def get_open_pos_opening_entry(pos_opening_entry: str | None):
	"""Return the POS Opening Entry if it exists and is currently open; otherwise throw."""
	if not pos_opening_entry:
		frappe.throw(
			_("No register is open. Open a register before recording a cash movement."),
			title=_("Register not open"),
		)
	opening = frappe.get_doc("POS Opening Entry", pos_opening_entry)
	if cint(opening.docstatus) != 1 or opening.status != "Open":
		frappe.throw(
			_("Register {0} is not open. Open a register before recording a cash movement.").format(
				pos_opening_entry
			),
			title=_("Register not open"),
		)
	return opening


def resolve_cash_mode_and_account(
	pos_profile: str, company: str, opening_entry=None
) -> tuple[str | None, str | None]:
	"""Find the POS Profile's Cash Mode of Payment and its ledger Account for the company."""
	cash_mode = None
	rows = frappe.get_all(
		"POS Payment Method",
		filters={"parent": pos_profile, "parenttype": "POS Profile"},
		fields=["mode_of_payment", "default"],
		order_by="idx asc",
	)
	for row in rows or []:
		mop = row.get("mode_of_payment")
		if not mop:
			continue
		if frappe.db.get_value("Mode of Payment", mop, "type") == "Cash":
			cash_mode = mop
			break

	# Fall back to a cash mode present on the opening entry if the profile was edited later.
	if not cash_mode and opening_entry is not None:
		for detail in opening_entry.get("balance_details") or []:
			mop = detail.get("mode_of_payment")
			if mop and frappe.db.get_value("Mode of Payment", mop, "type") == "Cash":
				cash_mode = mop
				break

	cash_account = None
	if cash_mode:
		cash_account = frappe.db.get_value(
			"Mode of Payment Account",
			{"parent": cash_mode, "parenttype": "Mode of Payment", "company": company},
			"default_account",
		)
	if not cash_account:
		cash_account = frappe.get_cached_value("Company", company, "default_cash_account")

	return cash_mode, cash_account


def get_default_contra_account(reason: str | None, company: str | None) -> str | None:
	"""Look up the configured default contra account for a reason and company."""
	if not reason or not company:
		return None
	return frappe.db.get_value(
		"Till Cash Reason Account",
		{"parent": reason, "parenttype": "Till Cash Reason", "company": company},
		"contra_account",
	)


def get_fallback_contra_account(company: str | None) -> str | None:
	"""Per-company fallback from Retail Store Settings."""
	if not company:
		return None
	if not frappe.db.exists("DocType", "Till Cash Fallback Account"):
		return None
	return frappe.db.get_value(
		"Till Cash Fallback Account",
		{"parent": "Retail Store Settings", "parenttype": "Retail Store Settings", "company": company},
		"contra_account",
	)


def resolve_contra_account(reason: str | None, company: str | None) -> str | None:
	account = get_default_contra_account(reason, company)
	if account:
		return account
	# Only unspecified "Other" movements automatically use the settings fallback.
	if reason in ("Other (In)", "Other (Out)"):
		return get_fallback_contra_account(company)
	return None


def missing_contra_message(reason, company) -> str:
	if reason in ("Other (In)", "Other (Out)"):
		return _(
			"No account is set up for '{0}' in {1}. Nothing was recorded. "
			"Ask a Store Manager to open Retail Store Settings and set Default till cash contra account for {1}, "
			"or set the default account on Till Cash Reason '{0}'."
		).format(reason, company)
	return _(
		"No account is set up for '{0}' in {1}. Nothing was recorded. "
		"A Store Manager or System Manager must choose an account for this movement, "
		"or set the default account on Till Cash Reason '{0}'."
	).format(reason, company)


def can_choose_contra_account() -> bool:
	return frappe.session.user == "Administrator" or bool(
		set(frappe.get_roles()).intersection({"Store Manager", "System Manager"})
	)


def validate_contra_account(
	contra_account: str, company: str, cash_account: str | None = None
) -> None:
	"""Ensure the contra account belongs to the company, is a ledger account, and differs from cash."""
	account = frappe.db.get_value(
		"Account", contra_account, ["company", "is_group"], as_dict=True
	)
	if not account:
		frappe.throw(_("Contra account {0} does not exist.").format(contra_account))
	if account.company != company:
		frappe.throw(
			_("Contra account {0} does not belong to company {1}.").format(contra_account, company)
		)
	if cint(account.is_group):
		frappe.throw(
			_("Contra account {0} is a group account. Choose a ledger account instead.").format(
				contra_account
			)
		)
	if cash_account and contra_account == cash_account:
		frappe.throw(
			_("Contra account cannot be the same as the till's cash account ({0}).").format(cash_account)
		)


def _derive_outlet_and_warehouse(pos_profile: str) -> tuple[str | None, str | None]:
	warehouse = frappe.db.get_value("POS Profile", pos_profile, "warehouse")
	outlet = None
	if warehouse:
		outlet = frappe.db.get_value("Store Outlets", {"warehouse": warehouse}, "name")
	return warehouse, outlet


def validate_movement(doc) -> None:
	"""Validate a Till Cash Movement on save."""
	check_manager_role()

	opening = get_open_pos_opening_entry(doc.get("pos_opening_entry"))
	if not doc.get("company"):
		doc.company = opening.company
	elif doc.company != opening.company:
		frappe.throw(
			_("Company {0} does not match the open register's company ({1}).").format(
				doc.company, opening.company
			)
		)

	if not doc.get("pos_profile"):
		doc.pos_profile = opening.pos_profile
	elif doc.pos_profile != opening.pos_profile:
		frappe.throw(
			_("POS Profile {0} does not match the open register ({1}).").format(
				doc.pos_profile, opening.pos_profile
			)
		)

	doc.warehouse, doc.outlet = _derive_outlet_and_warehouse(doc.pos_profile)

	if doc.get("direction") not in ("In", "Out"):
		frappe.throw(_("Direction must be In or Out."))

	doc.amount = flt(doc.get("amount"), 2)
	if doc.amount <= 0:
		frappe.throw(_("Amount must be greater than zero."))

	if not doc.get("reason"):
		frappe.throw(_("Choose a reason for this cash movement."))

	reason_row = frappe.db.get_value(
		"Till Cash Reason",
		doc.reason,
		["direction", "requires_note", "enabled", "requires_note_or_receipt"],
		as_dict=True,
	)
	if not reason_row:
		frappe.throw(_("Reason {0} does not exist.").format(doc.reason))
	if reason_row.get("enabled") == 0:
		frappe.throw(_("Reason {0} is disabled.").format(doc.reason))
	if reason_row.direction and reason_row.direction != doc.direction:
		frappe.throw(
			_("Reason {0} is only for Cash {1}, not Cash {2}.").format(
				doc.reason, reason_row.direction, doc.direction
			)
		)
	if cint(reason_row.requires_note) and not (doc.get("note") or "").strip():
		frappe.throw(
			_("Enter a note explaining this cash movement (required for {0}).").format(doc.reason),
			title=_("Note required"),
		)

	if cint(reason_row.get("requires_note_or_receipt")) or doc.reason == "Petty cash expense":
		flags = getattr(doc, "flags", None)
		pending = flags.get("pending_receipt") if flags is not None and hasattr(flags, "get") else None
		if not (doc.get("note") or "").strip() and not (doc.get("receipt_attachment") or "").strip() and not pending:
			frappe.throw(
				_("Add a note or attach a receipt for {0}.").format(doc.reason),
				title=_("Note or receipt required"),
			)

	doc.posted_by = doc.get("posted_by") or frappe.session.user
	doc.posting_date = doc.get("posting_date") or today()
	doc.posting_time = doc.get("posting_time") or nowtime()

	mode_of_payment, cash_account = resolve_cash_mode_and_account(
		doc.pos_profile, doc.company, opening_entry=opening
	)
	doc.mode_of_payment = mode_of_payment
	doc.cash_account = cash_account

	if not doc.get("contra_account"):
		doc.contra_account = resolve_contra_account(doc.reason, doc.company)

	if doc.get("contra_account"):
		validate_contra_account(doc.contra_account, doc.company, doc.cash_account)


def validate_movement_for_submit(doc) -> None:
	"""Additional checks required before posting the Journal Entry on submit."""
	check_manager_role()
	get_open_pos_opening_entry(doc.get("pos_opening_entry"))

	if not doc.get("cash_account"):
		frappe.throw(
			_("No cash account is configured for POS Profile {0} in company {1}.").format(
				doc.pos_profile, doc.company
			),
			title=_("Cash account missing"),
		)

	if not doc.get("contra_account"):
		frappe.throw(
			missing_contra_message(doc.reason, doc.company),
			title=_("Cash account setup needed"),
		)

	validate_contra_account(doc.contra_account, doc.company, doc.cash_account)


def build_journal_entry_payload(doc) -> dict:
	"""Build the Cash Entry Journal Entry dict for a Till Cash Movement.

	Out: credit till cash_account, debit contra_account.
	In:  debit till cash_account, credit contra_account.
	"""
	amount = flt(doc.amount, 2)
	cost_center = frappe.get_cached_value("Company", doc.company, "cost_center")

	if doc.direction == "Out":
		debit_account = doc.contra_account
		credit_account = doc.cash_account
	else:
		debit_account = doc.cash_account
		credit_account = doc.contra_account

	remark_parts = [
		_("Till Cash {0} ({1})").format(doc.direction, doc.name),
		_("Reason: {0}").format(doc.reason),
		_("Register: {0} ({1})").format(doc.pos_profile, doc.pos_opening_entry),
		_("By: {0}").format(doc.posted_by),
	]
	note = (doc.get("note") or "").strip()
	if note:
		remark_parts.append(_("Note: {0}").format(note))

	debit_row = {"account": debit_account, "debit_in_account_currency": amount}
	credit_row = {"account": credit_account, "credit_in_account_currency": amount}
	if cost_center:
		debit_row["cost_center"] = cost_center
		credit_row["cost_center"] = cost_center

	return {
		"doctype": "Journal Entry",
		"voucher_type": "Cash Entry",
		"company": doc.company,
		"posting_date": doc.posting_date,
		"user_remark": " | ".join(remark_parts),
		"accounts": [debit_row, credit_row],
	}


def create_journal_entry(doc) -> str:
	"""Create and submit the Cash Entry Journal Entry for a submitted movement."""
	payload = build_journal_entry_payload(doc)
	je = frappe.get_doc(payload)
	je.flags.ignore_permissions = True
	je.insert()
	je.submit()
	return je.name


def cancel_journal_entry(doc) -> None:
	"""Cancel the linked Journal Entry when a Till Cash Movement is cancelled."""
	je_name = doc.get("journal_entry")
	if not je_name:
		return
	je = frappe.get_doc("Journal Entry", je_name)
	if cint(je.docstatus) == 1:
		je.flags.ignore_permissions = True
		je.cancel()


def get_submitted_movements(pos_opening_entry: str | None) -> list[dict]:
	"""All submitted Till Cash Movements for a POS Opening Entry, oldest first."""
	if not pos_opening_entry:
		return []
	return frappe.get_all(
		"Till Cash Movement",
		filters={"pos_opening_entry": pos_opening_entry, "docstatus": 1},
		fields=[
			"name",
			"direction",
			"amount",
			"reason",
			"note",
			"posted_by",
			"posting_date",
			"posting_time",
			"receipt_attachment",
			"mode_of_payment",
			"cash_account",
			"contra_account",
			"journal_entry",
		],
		order_by="posting_date asc, posting_time asc, creation asc",
	)


def get_deposits(pos_opening_entry: str | None) -> float:
	"""Cash the web register took for layaways and sales on account in this shift.

	These are Payment Entries, which ERPNext's closing doesn't know about.
	"""
	if not pos_opening_entry:
		return 0.0
	rows = frappe.get_all(
		"Payment Entry",
		filters={"retail_opening_entry": pos_opening_entry, "docstatus": 1},
		fields=["paid_amount"],
	)
	return flt(sum(flt(row.get("paid_amount")) for row in rows), 2)


def signed_amount(movement: dict) -> float:
	"""Positive for Cash In, negative for Cash Out."""
	amt = flt(movement.get("amount"), 2)
	return amt if movement.get("direction") == "In" else -amt


def format_movements_summary(movements: list[dict]) -> str:
	"""Plain-text summary of a shift's cash movements for POS Closing Entry."""
	if not movements:
		return ""
	lines = []
	net = 0.0
	for m in movements:
		amt = signed_amount(m)
		net += amt
		sign = "+" if amt >= 0 else "-"
		line = f"{m.get('name')}: {sign}{abs(amt):.2f} ({m.get('reason')}) by {m.get('posted_by')}"
		note = (m.get("note") or "").strip()
		if note:
			line += f" — {note}"
		lines.append(line)
	sign = "+" if net >= 0 else "-"
	lines.append(f"Net till cash movement: {sign}{abs(flt(net, 2)):.2f}")
	return "\n".join(lines)


def _find_cash_reconciliation_row(doc, preferred_mode: str | None = None):
	"""Return the Cash row on POS Closing Entry.payment_reconciliation, or None."""
	rows = doc.get("payment_reconciliation") or []
	if preferred_mode:
		for row in rows:
			if row.get("mode_of_payment") == preferred_mode:
				return row
	for row in rows:
		mop = row.get("mode_of_payment")
		if mop and frappe.db.get_value("Mode of Payment", mop, "type") == "Cash":
			return row
	return None


def adjust_pos_closing_entry(doc, method=None) -> None:
	"""doc_events validate on POS Closing Entry.

	Adds the net submitted Till Cash Movements for this POS Opening Entry to the
	Cash row's expected_amount so the closing count balances. Tracks the applied
	net on till_cash_net_movement so repeated saves of a draft never double-count.
	"""
	if not doc.get("pos_opening_entry"):
		return

	movements = get_submitted_movements(doc.pos_opening_entry)
	deposits = get_deposits(doc.pos_opening_entry)
	net = flt(sum(signed_amount(m) for m in movements) + deposits, 2)
	already_applied = flt(doc.get("till_cash_net_movement"), 2)
	delta = flt(net - already_applied, 2)

	doc.till_cash_movements_summary = format_movements_summary(movements)
	if deposits:
		line = f"Cash for layaways and sales on account: +{deposits:.2f}"
		doc.till_cash_movements_summary = "\n".join(filter(None, [doc.till_cash_movements_summary, line]))

	if not delta:
		doc.till_cash_net_movement = net
		return

	# Prefer the mode of payment recorded on the movements, else the profile's cash mode.
	preferred_mode = next((m.get("mode_of_payment") for m in movements if m.get("mode_of_payment")), None)
	if not preferred_mode and doc.get("pos_profile") and doc.get("company"):
		preferred_mode, _acc = resolve_cash_mode_and_account(doc.pos_profile, doc.company)

	cash_row = _find_cash_reconciliation_row(doc, preferred_mode=preferred_mode)
	if cash_row is None and preferred_mode:
		cash_row = doc.append(
			"payment_reconciliation",
			{
				"mode_of_payment": preferred_mode,
				"opening_amount": 0,
				"expected_amount": 0,
				"closing_amount": 0,
				"difference": 0,
			},
		)

	if cash_row is None:
		return

	cash_row.expected_amount = flt(flt(cash_row.get("expected_amount")) + delta, 2)
	cash_row.difference = flt(flt(cash_row.get("closing_amount")) - cash_row.expected_amount, 2)
	doc.till_cash_net_movement = net


def add_closing_movements_comment(doc, method=None) -> None:
	"""doc_events on_submit on POS Closing Entry: record a timeline comment of cash movements."""
	if not doc.get("pos_opening_entry"):
		return
	summary = (doc.get("till_cash_movements_summary") or "").strip()
	if not summary:
		movements = get_submitted_movements(doc.pos_opening_entry)
		summary = format_movements_summary(movements)
	if not summary:
		return
	html = "<br>".join(frappe.utils.escape_html(line) for line in summary.splitlines())
	doc.add_comment("Comment", _("Till cash movements during this shift:<br>{0}").format(html))


@frappe.whitelist()
def get_till_cash_context(pos_opening_entry: str) -> dict:
	"""Data needed to draw the Cash In / Out dialog on the POS page."""
	check_manager_role()
	opening = get_open_pos_opening_entry(pos_opening_entry)
	company = opening.company
	pos_profile = opening.pos_profile
	currency = frappe.get_cached_value("Company", company, "default_currency")
	mode_of_payment, cash_account = resolve_cash_mode_and_account(
		pos_profile, company, opening_entry=opening
	)

	reasons = frappe.get_all(
		"Till Cash Reason",
		filters={"enabled": 1},
		fields=["name", "reason_name", "direction", "requires_note", "requires_note_or_receipt"],
		order_by="reason_name asc",
	)
	for r in reasons:
		r["default_contra_account"] = resolve_contra_account(r["name"], company)
		if r["name"] == "Petty cash expense":
			r["requires_note_or_receipt"] = 1

	movements = get_submitted_movements(opening.name)
	net = flt(sum(signed_amount(m) for m in movements), 2)

	context = {
		"pos_opening_entry": opening.name,
		"pos_profile": pos_profile,
		"company": company,
		"currency": currency,
		"mode_of_payment": mode_of_payment,
		"cash_account": cash_account,
		"reasons": reasons,
		"movements": movements,
		"net_movement": net,
	}
	from retail_store.pos.blind_cash import filter_cash_management, is_blind

	return filter_cash_management(context) if is_blind() else context


@frappe.whitelist()
def get_web_cash_management(pos_opening_entry: str) -> dict:
	"""Current shift's cash movements and the same expected cash shown on Close."""
	from retail_store.pos import close_preview
	from retail_store.pos.access import require_till
	from retail_store.pos.cash import _load_open_entry

	require_till()
	check_manager_role()
	get_open_pos_opening_entry(pos_opening_entry)
	opening = _load_open_entry(pos_opening_entry)
	context = get_till_cash_context(opening.name)
	summary = {}
	close_preview.expected_rows(opening, breakdown=summary)

	names = {}

	def fullname(user):
		if not user:
			return ""
		if user not in names:
			names[user] = frappe.utils.get_fullname(user) or user
		return names[user]

	movements = []
	for movement in reversed(context["movements"]):
		row = dict(movement)
		row["posting_date"] = str(row.get("posting_date") or "")
		row["posting_time"] = str(row.get("posting_time") or "00:00:00")
		row["signed_amount"] = signed_amount(movement)
		row["cashier_name"] = fullname(row.get("posted_by"))
		movements.append(row)

	manager = can_choose_contra_account()
	accounts = []
	if manager:
		rows = frappe.get_all(
			"Account",
			filters={"company": opening.company, "is_group": 0, "disabled": 0},
			fields=["name", "account_type"],
			order_by="name asc",
			limit_page_length=0,
		)
		accounts = [
			row.get("name") for row in rows
			if row.get("name") != context.get("cash_account")
			and row.get("account_type") not in ("Receivable", "Payable")
		]
	context.update(
		{
			"can_choose_contra_account": manager,
			"contra_accounts": accounts,
			"opening_time": str(opening.period_start_date or ""),
			"opened_by": opening.user,
			"opened_by_name": fullname(opening.user),
			"cashier": frappe.session.user,
			"cashier_name": fullname(frappe.session.user),
			"movements": movements,
			"summary": summary,
		}
	)
	from retail_store.pos.blind_cash import filter_cash_management, is_blind

	return filter_cash_management(context) if is_blind() else context


def decode_receipt(filename, content) -> tuple[str, bytes]:
	"""Decode a receipt uploaded with a cash movement."""
	import base64
	import binascii
	import os

	name = os.path.basename(str(filename or "").replace("\\", "/"))
	extension = os.path.splitext(name)[1].lower()
	if extension not in (".pdf", ".png", ".jpg", ".jpeg", ".webp"):
		frappe.throw(_("Attach a receipt as a PDF, PNG, JPG, or WebP file."))
	encoded = str(content or "")
	if encoded.startswith("data:") and "," in encoded:
		encoded = encoded.split(",", 1)[1]
	try:
		data = base64.b64decode(encoded, validate=True)
	except (binascii.Error, ValueError):
		frappe.throw(_("The receipt attachment could not be read."))
	if not data:
		frappe.throw(_("The receipt attachment is empty."))
	if len(data) > 5 * 1024 * 1024:
		frappe.throw(_("The receipt attachment must be 5 MB or smaller."))
	valid = (
		(extension == ".pdf" and data.startswith(b"%PDF"))
		or (extension == ".png" and data.startswith(b"\x89PNG\r\n\x1a\n"))
		or (extension in (".jpg", ".jpeg") and data.startswith(b"\xff\xd8\xff"))
		or (extension == ".webp" and data.startswith(b"RIFF") and data[8:12] == b"WEBP")
	)
	if not valid:
		frappe.throw(_("The receipt attachment does not match its file type."))
	return name, data


@frappe.whitelist(methods=["POST"])
def record_till_cash_movement(
	pos_opening_entry: str,
	direction: str,
	amount,
	reason: str,
	note: str | None = None,
	contra_account: str | None = None,
	receipt_filename: str | None = None,
	receipt_content: str | None = None,
) -> dict:
	"""Create and submit a Till Cash Movement from the POS Cash In / Out dialog."""
	check_manager_role()
	opening = get_open_pos_opening_entry(pos_opening_entry)
	manager = frappe.has_permission("Till Cash Movement", "submit")
	if not manager:
		# Cashiers have no rights on the record itself. They may only use it here, on their own
		# register, with the account that the reason is set up for.
		if opening.user != frappe.session.user:
			frappe.throw(_("You can only record cash movements on your own register."), frappe.PermissionError)
		# Store Managers and System Managers may choose an account for a reason that has none.
		if not (can_choose_contra_account() and not resolve_contra_account(reason, opening.company)):
			contra_account = None

	receipt = None
	if receipt_content:
		receipt = decode_receipt(receipt_filename, receipt_content)

	selected_contra = (contra_account or "").strip() or None
	effective_contra = selected_contra or resolve_contra_account(reason, opening.company)
	if not effective_contra:
		frappe.throw(
			missing_contra_message(reason, opening.company),
			title=_("Cash account setup needed"),
		)

	doc = frappe.get_doc(
		{
			"doctype": "Till Cash Movement",
			"company": opening.company,
			"pos_profile": opening.pos_profile,
			"pos_opening_entry": opening.name,
			"direction": direction,
			"amount": flt(amount, 2),
			"reason": reason,
			"note": (note or "").strip() or None,
			"contra_account": (contra_account or "").strip() or None,
			"posted_by": frappe.session.user,
			"posting_date": today(),
			"posting_time": nowtime(),
		}
	)
	doc.flags.ignore_permissions = not manager
	if receipt:
		doc.flags.pending_receipt = True
	doc.insert()
	if receipt:
		from frappe.utils.file_manager import save_file

		file = save_file(
			receipt[0], receipt[1], "Till Cash Movement", doc.name,
			is_private=1, df="receipt_attachment",
		)
		doc.receipt_attachment = file.file_url
		doc.db_set("receipt_attachment", file.file_url)
	doc.submit()

	return {
		"name": doc.name,
		"direction": doc.direction,
		"amount": doc.amount,
		"reason": doc.reason,
		"note": doc.note,
		"receipt_attachment": doc.get("receipt_attachment"),
		"cash_account": doc.cash_account,
		"contra_account": doc.contra_account,
		"journal_entry": doc.journal_entry,
		"posted_by": doc.posted_by,
		"posting_date": str(doc.posting_date),
		"posting_time": str(doc.posting_time),
		"currency": frappe.get_cached_value("Company", doc.company, "default_currency"),
	}
