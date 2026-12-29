// Store Schedule is called Store Shift now. Bookmarks and links in older emails keep working.
// Runs before the desk reads the address.
(() => {
	const { pathname, search, hash } = window.location;
	const path = pathname.replace(/\/store-schedule(?=\/|$)/, "/store-shift");
	if (path !== pathname) window.history.replaceState(null, "", path + search + hash);
})();
