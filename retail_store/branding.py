"""Runtime logo and branding for the retail website and receipts."""

from __future__ import annotations

import base64
import mimetypes
from pathlib import Path
from urllib.parse import unquote, urlsplit

import frappe

from retail_store.assets import retail_asset

SCREEN_LOGO = "images/crafted_logo_full.svg"
PRINT_LOGO = "images/crafted_logo_full.png"


def _setting(doctype: str, field: str):
	return frappe.db.get_single_value(doctype, field) or None


def current_company() -> str | None:
	"""Company of the signed-in user's current or preferred POS Profile."""
	user = frappe.session.user
	if not user or user == "Guest":
		return None
	try:
		from retail_store.pos.cash import list_pos_profiles
		from retail_store.pos.register import _open_shift, _preferred_profile

		shift = _open_shift()
		profiles = list_pos_profiles()
		profile = shift.pos_profile if shift else _preferred_profile(profiles, shift)
		if profile:
			company = frappe.db.get_value("POS Profile", profile, "company")
			if company:
				return company
	except Exception:
		# Branding must not prevent a page from loading for staff without a register.
		pass
	return frappe.defaults.get_user_default("company") or frappe.db.get_default("company") or None


def resolve_logo(company: str | None = None, pos_profile: str | None = None, for_print: bool = False) -> str:
	"""Company logo, then Navbar Settings, then Website Settings, then the bundled logo."""
	if not company and pos_profile:
		company = frappe.db.get_value("POS Profile", pos_profile, "company")
	candidates = []
	if company:
		candidates.append(frappe.db.get_value("Company", company, "company_logo"))
	for logo in candidates:
		if logo and str(logo).strip():
			return _printable(str(logo).strip()) if for_print else str(logo).strip()
	for doctype in ("Navbar Settings", "Website Settings"):
		logo = _setting(doctype, "app_logo")
		if logo and str(logo).strip():
			return _printable(str(logo).strip()) if for_print else str(logo).strip()
	if for_print:
		return _data_uri(Path(frappe.get_app_path("retail_store", "public", *PRINT_LOGO.split("/"))).read_bytes(), PRINT_LOGO)
	return retail_asset(SCREEN_LOGO)


def _data_uri(content: bytes | str, name: str) -> str:
	if isinstance(content, str):
		content = content.encode("utf-8")
	mime = mimetypes.guess_type(name)[0] or "image/png"
	return "data:" + mime + ";base64," + base64.b64encode(content).decode("ascii")


def _safe_path(root: Path, relative: str) -> Path | None:
	root = root.resolve()
	path = (root / relative).resolve()
	if path.is_relative_to(root) and path.is_file():
		return path
	return None


def _local_logo(path: str) -> Path | None:
	if path.startswith("/private/files/"):
		return _safe_path(Path(frappe.get_site_path("private", "files")), path[len("/private/files/"):])
	if path.startswith("/files/"):
		return _safe_path(Path(frappe.get_site_path("public", "files")), path[len("/files/"):])
	if path.startswith("/assets/"):
		parts = path[len("/assets/"):].split("/", 1)
		if len(parts) == 2 and parts[0].replace("_", "").isalnum():
			try:
				return _safe_path(Path(frappe.get_app_path(parts[0], "public")), parts[1])
			except Exception:
				return None
	return None


def _printable(logo: str) -> str:
	"""Embed stored logos so browser printing and PDF generation need no extra request."""
	if logo.startswith("data:image/"):
		return logo
	parsed = urlsplit(logo)
	from frappe.utils import get_url

	site = urlsplit(get_url())
	local = not parsed.scheme and not parsed.netloc
	same_site = parsed.scheme in ("http", "https") and parsed.netloc == site.netloc
	if local or same_site:
		path = unquote(parsed.path)
		mime = mimetypes.guess_type(path)[0] or ""
		if mime.startswith("image/"):
			try:
				file = _local_logo(path)
				if file:
					return _data_uri(file.read_bytes(), path)
				# Some installations store uploaded files in remote storage.
				from frappe.core.doctype.file.utils import find_file_by_url

				doc = find_file_by_url(path)
				if doc:
					return _data_uri(doc.get_content(), path)
			except Exception:
				pass
		if local:
			return get_url(logo if logo.startswith("/") else "/" + logo)
		return logo
	if parsed.scheme in ("http", "https"):
		return logo
	if not parsed.scheme and parsed.netloc:
		return (site.scheme or "https") + ":" + logo
	return _data_uri(Path(frappe.get_app_path("retail_store", "public", *PRINT_LOGO.split("/"))).read_bytes(), PRINT_LOGO)


def website_brand(company: str | None = None) -> dict:
	company = company or current_company()
	alt = (frappe.db.get_value("Company", company, "company_name") if company else None) or "Crafted Goods"
	return {"logo": resolve_logo(company), "alt": alt}


def update_website_context(context):
	path = str(context.get("path") or "").strip("/")
	relevant = (
		context.get("retail_menu_page")
		or context.get("website_sidebar") == "Employee Side Bar"
		or path in ("register", "register-display", "catalog", "customers", "staff")
	)
	if not relevant:
		return
	return {"retail_brand": website_brand()}
