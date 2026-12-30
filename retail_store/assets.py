"""Cache-busting URLs for the retail website's CSS and JavaScript."""

import hashlib
import subprocess
from pathlib import Path
from urllib.parse import quote

import frappe

PREFIX = "/assets/retail_store/"
_cache: dict[str, tuple[tuple[int, int, int], str]] = {}
_fallback: str | None = None


def _fallback_version() -> str:
	global _fallback
	if _fallback is None:
		try:
			result = subprocess.run(
				["git", "rev-parse", "HEAD"],
				cwd=frappe.get_app_path("retail_store"),
				capture_output=True,
				text=True,
				timeout=2,
				check=True,
			)
			_fallback = result.stdout.strip()[:12] or None
		except Exception:
			_fallback = None
		if not _fallback:
			from retail_store import __version__
			_fallback = __version__
	return _fallback


def retail_asset(path: str) -> str:
	"""Return a website asset URL whose version changes when the file content changes."""
	path = str(path).split("?", 1)[0]
	if path.startswith(PREFIX):
		relative = path[len(PREFIX):]
	else:
		relative = path.lstrip("/")

	try:
		public = Path(frappe.get_app_path("retail_store", "public")).resolve()
		file = (public / relative).resolve()
		if not file.is_relative_to(public):
			raise ValueError("Asset is outside the public folder")
		stat = file.stat()
		signature = (stat.st_mtime_ns, stat.st_ctime_ns, stat.st_size)
		cached = _cache.get(str(file))
		if cached and cached[0] == signature:
			version = cached[1]
		else:
			version = hashlib.sha256(file.read_bytes()).hexdigest()[:16]
			_cache[str(file)] = (signature, version)
	except (OSError, ValueError):
		version = _fallback_version()
	return f"{PREFIX}{relative}?v={quote(version, safe='')}"


def set_asset_context(context) -> None:
	context.retail_asset = retail_asset


def update_website_context(context):
	"""Version website-wide assets, including the staff menu, on every website page."""
	values = {"retail_asset": retail_asset}
	for key in ("web_include_css", "web_include_js"):
		links = context.get(key)
		if links:
			versioned = []
			for link in links:
				if isinstance(link, str) and link.startswith(PREFIX):
					versioned.append(retail_asset(link))
				else:
					versioned.append(link)
			values[key] = versioned
	return values
