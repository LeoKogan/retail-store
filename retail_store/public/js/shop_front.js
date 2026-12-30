// The public shop (retail_store/shop_front.py): search and cart stay beside the menu on
// every screen size, and products start as a grid instead of the Webshop app's list.
frappe.ready(() => {
	if (!document.body.classList.contains("rs-shop")) return;
	const bar = document.querySelector(".navbar > .container");
	if (!bar) return;
	const icons = document.createElement("ul");
	icons.className = "rs-shop-icons";
	const label = __("Search products");
	icons.innerHTML = `<li><a class="nav-link" href="/all-products#search" title="${label}" aria-label="${label}">
		<svg viewBox="0 0 24 24" width="24" height="24" fill="none" stroke="currentColor" stroke-width="1.4"><circle cx="10.5" cy="10.5" r="7"/><path d="m16 16 5.5 5.5"/></svg></a></li>`;
	// The Webshop app shows, hides and counts this element, so it is moved and not copied.
	const cart = bar.querySelector(".shopping-cart");
	if (cart) icons.append(cart);
	bar.insertBefore(icons, bar.querySelector(".navbar-toggler"));

	if (location.hash === "#search") {
		// The Webshop app adds its search box after the page is ready.
		let tries = 0;
		const timer = setInterval(() => {
			const box = document.querySelector("#search-box, .product-search input, #product-listing input[type=search]");
			if (box) box.focus();
			if (box || ++tries > 30) clearInterval(timer);
		}, 100);
	}
});

try {
	if (!localStorage.getItem("product_view")) localStorage.setItem("product_view", "Grid View");
} catch (e) {
	// Storage can be blocked. The list view still works.
}
