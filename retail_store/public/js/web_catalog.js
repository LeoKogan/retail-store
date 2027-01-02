/* Catalog back office at /catalog. */
(function () {
  const root = document.getElementById("rs-catalog");
  const csrf = root.dataset.csrf;
  const showPriceBooks = root.dataset.showPriceBooks === "1";
  const NAV = [
    ["products", "Products"],
    ["promotions", "Promotions"],
    ["pricebooks", "Price books"],
    ["brands", "Brands"],
    ["suppliers", "Suppliers"],
    ["tags", "Product tags"],
    ["categories", "Product categories"],
    ["giftcards", "Gift cards"],
  ].filter(([key]) => key !== "pricebooks" || showPriceBooks);
  const requested = new URLSearchParams(location.search).get("page");
  const pages = ["products", "promotions", "pricebooks", "brands", "suppliers", "tags", "categories", "giftcards"]
    .filter((key) => key !== "pricebooks" || showPriceBooks);
  if (requested === "pricebooks" && !showPriceBooks) {
    const url = new URL(location.href);
    url.searchParams.set("page", "products");
    history.replaceState(history.state, "", url.pathname + url.search + url.hash);
  }
  const state = { page: pages.includes(requested) ? requested : "products", boot: null, product: new URLSearchParams(location.search).get("product") || "", filters: { channel_status: "Active" }, rows: [], start: 0, limit: 50, scroll: [0, 0], request: 0 };

  async function call(method, args) {
    const res = await fetch("/api/method/" + method, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Frappe-CSRF-Token": csrf },
      body: JSON.stringify(args || {}),
    });
    const data = await res.json();
    if (!res.ok || data.exc) {
      let msg = res.status === 403 ? "Your role can't do this." : "Request failed";
      try { msg = JSON.parse(data._server_messages).map((m) => JSON.parse(m).message).join(" ").replace(/<[^>]*>/g, ""); } catch (e) {}
      throw new Error(msg);
    }
    return data.message;
  }
  const money = (v) => (Number(v) || 0).toLocaleString("en-CA", { style: "currency", currency: "CAD" });
  const esc = (v) => String(v == null ? "" : v).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

  async function load() {
    state.boot = await call("retail_store.pos.catalog.catalog_boot");
    await render();
  }

  async function render() {
    if (state.page === "pricebooks" && !showPriceBooks) state.page = "products";
    const page = state.page;
    const request = ++state.request;
    let body = "";
    if (page === "products" && state.product) body = await productPage(state.product);
    else if (page === "products") body = await productsPage();
    else if (page === "promotions") body = await promotionsPage();
    else if (page === "pricebooks") body = await priceBooksPage();
    else if (page === "brands") body = await simpleList("Brands", "retail_store.pos.catalog.list_brands", "brand", "save_brand");
    else if (page === "suppliers") body = await suppliersPage();
    else if (page === "tags") body = await tagsPage();
    else if (page === "categories") body = await simpleList("Product categories", "retail_store.pos.catalog.list_categories", "item_group_name", "save_category");
    else if (page === "giftcards") body = await giftCardsPage();
    // Another page was opened while this one was loading.
    if (request !== state.request) return;
    root.innerHTML = `

      <main class="main">${body}</main>`;
    bind();
  }

  function productUrl(sku) {
    const url = new URL(location.href);
    url.searchParams.set("page", "products");
    if (sku) url.searchParams.set("product", sku);
    else url.searchParams.delete("product");
    return url.pathname + url.search;
  }

  // The part that scrolls is the page body or the window, depending on the website's theme.
  const scrollers = () => [document.body, document.documentElement];

  async function openProduct(sku) {
    if (!state.product) state.scroll = scrollers().map((el) => el.scrollTop);
    history.pushState(null, "", productUrl(sku));
    await showAddress();
  }

  // Shows the product, or the list, that the page's address names.
  async function showAddress() {
    const params = new URLSearchParams(location.search);
    state.product = params.get("product") || "";
    state.page = pages.includes(params.get("page")) ? params.get("page") : "products";
    await render();
    scrollers().forEach((el, i) => { el.scrollTop = state.product ? 0 : state.scroll[i]; });
  }

  // "#" would cut the address of a picture short.
  const picture = (src, cls) => src
    ? `<img class="${cls}" src="${esc(src).replace(/#/g, "%23")}" alt="" loading="lazy">`
    : `<span class="${cls} rs-no-picture"></span>`;
  const quantity = (v) => (Number(v) || 0).toLocaleString("en-CA");
  const productLink = (sku, html) => `<a class="open-product" href="${esc(productUrl(sku))}" data-sku="${esc(sku)}">${html}</a>`;

  async function productPage(sku) {
    const back = `<p><a class="open-product" href="${esc(productUrl(""))}" data-sku="">← All products</a></p>`;
    let p;
    try {
      p = await call("retail_store.pos.catalog.get_product_page", { item_code: sku });
    } catch (e) {
      return `${back}<h1>Product</h1><p role="alert">${esc(e.message)}</p>`;
    }
    const own = p.rows.find((r) => r.item_code === p.item_code);
    const prices = p.rows.map((r) => r.retail_price);
    const low = Math.min(...prices), high = Math.max(...prices);
    const price = own ? money(own.retail_price) : low === high ? money(low) : `${money(low)} to ${money(high)}`;
    const total = own ? own.available_to_sell : p.rows.reduce((sum, r) => sum + r.available_to_sell, 0);
    const chosen = own ? own.options : [];
    const details = [
      ["SKU", esc(p.item_code)],
      ...chosen.map((o) => [esc(o.name), esc(o.value)]),
      ["Barcode", p.barcodes.map(esc).join("<br>")],
      ["Brand", esc(p.brand)],
      ["Category", esc(p.item_group)],
      ["Supplier", p.suppliers.map((s) => esc(s.supplier) + (s.supplier_part_no ? ` (${esc(s.supplier_part_no)})` : "")).join("<br>")],
      ["Tags", p.tags.map(esc).join(", ")],
      ["Channels", esc(p.channels)],
      ["Created", esc(p.created)],
    ].filter(([, value]) => value);
    return `${back}
      <div class="rs-product-page">
        ${picture(p.image, "rs-product-picture")}
        <div>
          <div class="rs-page-head">
            <h1>${esc(p.is_family ? p.main_name : p.item_name)}</h1>
            ${p.can_edit && !p.has_variants ? `<button class="btn edit-item" data-sku="${esc(p.item_code)}">Edit</button>` : ""}
          </div>
          ${p.disabled ? '<p class="rs-product-inactive">This product is inactive.</p>' : ""}
          <p class="rs-product-price">${price}</p>
          <p>${quantity(total)} available to sell</p>
          <dl>${details.map(([label, value]) => `<dt>${label}</dt><dd>${value}</dd>`).join("")}</dl>
        </div>
      </div>
      ${p.description ? `<h2>Description</h2><p class="rs-product-text">${esc(p.description)}</p>` : ""}
      ${p.is_family ? variantsTable(p) : stockTable(p)}`;
  }

  function variantsTable(p) {
    const names = [...new Set(p.rows.flatMap((r) => r.options.map((o) => o.name)))];
    const option = (r, name) => (r.options.find((o) => o.name === name) || {}).value || "";
    return `<h2>Variants (${p.rows.length})</h2>
      <div class="rs-table-scroll"><table>
        <thead><tr><th></th>${names.map((n) => `<th>${esc(n)}</th>`).join("")}<th>SKU</th><th>Retail price</th>${p.stores.map((s) => `<th class="num">${esc(s)}</th>`).join("")}<th class="num">Available to sell</th></tr></thead>
        <tbody>${p.rows.map((r) => `<tr class="product-row${r.item_code === p.item_code ? " current" : ""}" ${r.item_code === p.item_code ? 'aria-current="true"' : ""}>
          <td>${picture(r.image, "rs-thumb")}</td>
          ${names.map((n) => `<td>${esc(option(r, n))}</td>`).join("")}
          <td>${productLink(r.item_code, esc(r.item_code))}${r.disabled ? " (inactive)" : ""}</td>
          <td>${money(r.retail_price)}</td>
          ${r.stock.map((q) => `<td class="num">${quantity(q)}</td>`).join("")}<td class="num">${quantity(r.available_to_sell)}</td>
        </tr>`).join("")}</tbody>
      </table></div>`;
  }

  function stockTable(p) {
    const row = p.rows[0];
    if (!p.stores.length || p.has_variants) return "";
    return `<h2>Stock</h2>
      <div class="rs-table-scroll"><table class="rs-stock">
        <thead><tr><th>Store</th><th class="num">Available to sell</th></tr></thead>
        <tbody>${p.stores.map((s, i) => `<tr><td>${esc(s)}</td><td class="num">${quantity(row.stock[i])}</td></tr>`).join("")}</tbody>
      </table></div>`;
  }

  async function productsPage() {
    const data = await call("retail_store.pos.catalog.list_products", { filters: state.filters, start: state.start, limit: state.limit });
    state.rows = data.rows || [];
    state.start = data.start;
    const last = data.start + state.rows.length;
    const b = state.boot;
    const addDisabled = !data.allow_add_product;
    return `
      <div class="banner rs-page-head">
        <div><h1>Products</h1><p class="rs-page-desc">Add, view and edit your products in one place.</p></div>
        <div>
          <button class="btn" id="import-btn">Import</button>
          <button class="btn primary" id="add-btn" ${addDisabled ? "disabled title='Add product is off until the Feb 1, 2027 cutover'" : ""}>Add product</button>
        </div>
      </div>
      <div class="filters">
        <div><label>Search for products</label><input id="f-search" placeholder="Enter name, SKU, handle or supplier code" value="${esc(state.filters.search || "")}"></div>
        <div><label>Product category</label><select id="f-cat"><option value="">Select a category</option>${(b.categories || []).map((c) => `<option ${state.filters.item_group === c ? "selected" : ""}>${esc(c)}</option>`).join("")}</select></div>
        <div><label>Tags</label><input id="f-tag" placeholder="Enter tags" value="${esc(state.filters.tag || "")}"></div>
        <div><label>Supplier</label><select id="f-sup"><option value="">Select a supplier</option>${(b.suppliers || []).map((c) => `<option ${state.filters.supplier === c ? "selected" : ""}>${esc(c)}</option>`).join("")}</select></div>
        <div><label>Brand</label><select id="f-brand"><option value="">Select a brand</option>${(b.brands || []).map((c) => `<option ${state.filters.brand === c ? "selected" : ""}>${esc(c)}</option>`).join("")}</select></div>
        <div><label>Channel status</label><select id="f-status">${["Active", "Inactive", "All"].map((c) => `<option ${state.filters.channel_status === c ? "selected" : ""}>${c}</option>`).join("")}</select></div>
        <div><label>Channel</label><select id="f-channel"><option value="">Any channel</option>${["In-store", "Online"].map((c) => `<option ${state.filters.channel === c ? "selected" : ""}>${c}</option>`).join("")}</select></div>
        <div><label>Purchase order number</label><input id="f-po" placeholder="Enter order numbers" value="${esc(state.filters.purchase_order || "")}"></div>
      </div>
      <div class="row-actions">
        <button class="btn" id="clear-filters">Clear filters</button>
        <button class="btn primary" id="search-btn">Search</button>
      </div>
      <div class="row-actions" id="products-top"><button class="btn" id="export-btn">Export list</button></div>
      <div class="rs-table-scroll"><table>
        <thead><tr><th></th><th>Product</th><th>Brand</th><th>Supplier</th><th>Available to sell</th><th>Retail price</th><th>Channels</th><th>Created</th><th></th></tr></thead>
        <tbody>
          ${state.rows.map((r) => `<tr class="product-row">
            <td>${picture(r.image, "rs-thumb")}</td>
            <td>${productLink(r.item_code, esc(r.item_name))}<div style="color:var(--text-muted);font-size:12px">${esc(r.item_code)}</div></td>
            <td>${esc(r.brand || "")}</td><td>${esc(r.supplier || "")}</td>
            <td>${r.available_to_sell}</td><td>${money(r.retail_price)}</td>
            <td>${esc(r.channels)}</td><td>${esc(r.created)}</td>
            <td><button class="btn edit-item" data-sku="${esc(r.item_code)}">Edit</button></td>
          </tr>`).join("")}
        </tbody>
      </table></div>
      <div class="supplier-pagination">
        <span role="status">${data.total ? `Showing ${quantity(data.start + 1)}–${quantity(last)} of ${quantity(data.total)} products` : "No products match these filters."}</span>
        <div class="row-actions">
          <label for="products-limit" class="supplier-inline-label">Rows per page</label>
          <select id="products-limit">${[25, 50, 100].map((n) => `<option ${n === state.limit ? "selected" : ""}>${n}</option>`).join("")}</select>
          <button type="button" class="btn" id="products-prev" ${data.start <= 0 ? "disabled" : ""}>Previous</button>
          <button type="button" class="btn" id="products-next" ${last >= data.total ? "disabled" : ""}>Next</button>
        </div>
      </div>`;
  }

  async function promotionsPage() {
    const data = await call("retail_store.pos.catalog.list_promotions");
    return `<div class="rs-page-head"><div><h1>Promotions</h1><p class="rs-page-desc">Pricing Rules, Promotional Schemes and Coupon Codes.</p></div></div>
      <div class="filters">
        <div><label>Name</label><input id="p-title"></div>
        <div><label>Discount %</label><input id="p-pct" type="number"></div>
        <div><label>Promo code (optional)</label><input id="p-code"></div>
      </div>
      <button class="btn primary" id="save-promo">Add promotion</button>
      <h3>Pricing Rules</h3>
      <table><thead><tr><th>Name</th><th>Discount</th><th>Disabled</th></tr></thead>
      <tbody>${(data.pricing_rules || []).map((r) => `<tr><td>${esc(r.title || r.name)}</td><td>${r.discount_percentage || ""}</td><td>${r.disable ? "Yes" : "No"}</td></tr>`).join("")}</tbody></table>
      <h3>Coupon Codes</h3>
      <table><thead><tr><th>Code</th><th>Rule</th><th>Valid to</th></tr></thead>
      <tbody>${(data.coupons || []).map((r) => `<tr><td>${esc(r.coupon_code || r.name)}</td><td>${esc(r.pricing_rule || "")}</td><td>${esc(r.valid_upto || "")}</td></tr>`).join("")}</tbody></table>`;
  }

  async function priceBooksPage() {
    const rows = await call("retail_store.pos.catalog.list_price_books");
    return `<div class="rs-page-head"><div><h1>Price books</h1></div></div>
      <div class="filters"><div><label>Name</label><input id="pb-name"></div></div>
      <button class="btn primary" id="save-pb">Add price book</button>
      <table><thead><tr><th>Name</th><th>Currency</th><th>Selling</th><th>Enabled</th></tr></thead>
      <tbody>${rows.map((r) => `<tr><td>${esc(r.name)}</td><td>${esc(r.currency)}</td><td>${r.selling ? "Yes" : ""}</td><td>${r.enabled ? "Yes" : "No"}</td></tr>`).join("")}</tbody></table>`;
  }

  async function simpleList(title, listMethod, field, saveMethod) {
    const rows = await call(listMethod);
    const addLabel = title === "Brands" ? "Add brand" : title === "Suppliers" ? "Add supplier" : "Add category";
    return `<div class="banner rs-page-head"><div><h1>${title}</h1><p class="rs-page-desc">${title === "Brands" ? "A list of all of your brands." : title === "Suppliers" ? "View and manage your suppliers." : "A list of your product categories."}</p></div>
        <button class="btn primary" id="open-simple" data-method="${saveMethod}" data-field="${field}">${addLabel}</button></div>
      <table><thead><tr><th>Name</th><th>Description</th><th>Number of products</th></tr></thead>
      <tbody>${rows.map((r) => `<tr><td>${esc(r[field] || r.name)}</td><td>${esc(r.description || "")}</td><td>${r.product_count || 0}</td></tr>`).join("")}</tbody></table>`;
  }

  // Supplier filters, sorting and paging are handled by the server.
  const supplierState = {
    filters: {}, start: 0, limit: 50, sort_by: "supplier_name", sort_order: "asc",
    data: null, timer: null, request: 0,
  };

  function supplierEsc(v) {
    return esc(v).replace(/'/g, "&#39;");
  }

  async function fetchSuppliers() {
    const s = supplierState;
    return call("retail_store.pos.catalog_suppliers.search_suppliers", {
      filters: s.filters, start: s.start, limit: s.limit,
      sort_by: s.sort_by, sort_order: s.sort_order,
    });
  }

  function supplierOptions(values, selected) {
    return values.map(([value, label]) =>
      `<option value="${supplierEsc(value)}" ${value === (selected || "") ? "selected" : ""}>${supplierEsc(label)}</option>`
    ).join("");
  }

  function supplierResults() {
    const s = supplierState;
    const d = s.data;
    const rows = d.rows || [];
    const columns = [
      ["supplier_name", "Name"], ["contact_name", "Contact"], ["email", "Email"],
      ["phone", "Phone"], ["supplier_group", "Supplier group"],
      ["product_count", "Number of products"], ["disabled", "Status"],
    ];
    const header = columns.map(([key, label]) => {
      const active = s.sort_by === key;
      const aria = active ? (s.sort_order === "asc" ? "ascending" : "descending") : "none";
      const arrow = active ? (s.sort_order === "asc" ? " ▲" : " ▼") : "";
      return `<th scope="col" aria-sort="${aria}"><button type="button" class="supplier-sort" data-supplier-sort="${key}">${label}${arrow}</button></th>`;
    }).join("");
    const lines = (values, scheme) => (values || []).length
      ? values.map((v) => {
          const href = scheme === "tel" ? String(v).replace(/[^0-9+*#]/g, "") : encodeURIComponent(v).replace(/%40/g, "@");
          return `<div><a href="${scheme}:${supplierEsc(href)}">${scheme === 'mailto' ? String(v).split('@').map(supplierEsc).join('@<wbr>') : supplierEsc(v)}</a></div>`;
        }).join("")
      : "—";
    const body = rows.map((r) => `<tr>
      <td><strong>${supplierEsc(r.supplier_name || r.name)}</strong>
        ${r.description ? `<div class="supplier-description">${supplierEsc(r.description)}</div>` : ""}</td>
      <td>${supplierEsc(r.contact_name || "—")}</td>
      <td>${lines(r.emails, "mailto")}</td>
      <td>${lines(r.phones, "tel")}</td>
      <td>${supplierEsc(r.supplier_group || "—")}</td>
      <td>${Number(r.product_count) || 0}</td>
      <td>${Number(r.disabled) ? "Disabled" : "Enabled"}</td>
    </tr>`).join("");
    const first = d.total ? d.start + 1 : 0;
    const last = d.start + rows.length;
    return `
      <div class="supplier-table"><table><thead><tr>${header}</tr></thead>
      <tbody>${body || '<tr><td colspan="7">No suppliers match these filters.</td></tr>'}</tbody></table></div>
      <div class="supplier-pagination">
        <span role="status">${d.total ? `Showing ${first}–${last} of ${d.total} suppliers` : "0 suppliers"}</span>
        <div class="row-actions">
          <label for="sup-limit" class="supplier-inline-label">Rows per page</label>
          <select id="sup-limit">${supplierOptions([["25","25"],["50","50"],["100","100"]], String(s.limit))}</select>
          <button type="button" class="btn" id="sup-prev" ${d.start <= 0 ? "disabled" : ""}>Previous</button>
          <button type="button" class="btn" id="sup-next" ${last >= d.total ? "disabled" : ""}>Next</button>
        </div>
      </div>`;
  }

  async function suppliersPage() {
    clearTimeout(supplierState.timer);
    supplierState.request++;
    supplierState.data = await fetchSuppliers();
    supplierState.start = supplierState.data.start;
    const f = supplierState.filters;
    const options = supplierState.data.options || {};
    const select = (id, key, label, values) =>
      `<div><label for="${id}">${label}</label><select id="${id}" data-supplier-filter="${key}">${supplierOptions(values, f[key])}</select></div>`;
    const presence = (noun) => [["", "All"], ["yes", "Has " + noun], ["no", "No " + noun]];
    return `<div class="banner rs-page-head"><div><h1>Suppliers</h1><p class="rs-page-desc">View and manage your suppliers.</p></div>
        <button class="btn primary" id="open-simple" data-method="save_supplier" data-field="supplier_name">Add supplier</button></div>
      <form id="supplier-filters" aria-label="Filter suppliers">
        <div class="filters">
          <div><label for="sup-search">Search</label><input id="sup-search" type="search" data-supplier-filter="search"
            placeholder="Supplier, contact, email or phone" value="${supplierEsc(f.search || "")}"></div>
          ${select("sup-email", "has_email", "Email", presence("email"))}
          ${select("sup-phone", "has_phone", "Phone", presence("phone"))}
          ${select("sup-status", "status", "Status", [["", "All"], ["enabled", "Enabled"], ["disabled", "Disabled"]])}
          ${select("sup-group", "supplier_group", "Supplier group", [["", "All groups"], ...(options.supplier_groups || []).map((v) => [v, v])])}
          ${select("sup-type", "supplier_type", "Supplier type", [["", "All types"], ...(options.supplier_types || []).map((v) => [v, v])])}
          ${select("sup-contact", "has_contact", "Contact name", presence("contact name"))}
          ${select("sup-products", "has_products", "Products", presence("products"))}
          <div class="supplier-checkbox"><label for="sup-consignors"><input type="checkbox" id="sup-consignors"
            data-supplier-filter="show_consignors" value="yes" ${f.show_consignors === "yes" ? "checked" : ""}> Show consignors</label></div>
          <div class="supplier-filter-actions"><button type="submit" class="btn primary">Search</button>
            <button type="button" class="btn" id="sup-clear">Clear filters</button></div>
        </div>
      </form>
      <p id="sup-error" role="alert" hidden></p>
      ${supplierState.data.contacts_visible ? "" : '<p class="rs-page-desc">Your role does not have access to supplier contact details.</p>'}
      <div id="sup-results" aria-live="polite">${supplierResults()}</div>`;
  }

  function bindSuppliers() {
    const form = root.querySelector("#supplier-filters");
    if (!form) return;
    const s = supplierState;
    const results = root.querySelector("#sup-results");
    const error = root.querySelector("#sup-error");

    function readFilters() {
      const filters = {};
      form.querySelectorAll("[data-supplier-filter]").forEach((el) => {
        // A checkbox only counts when it is ticked.
        if (el.type === "checkbox") {
          if (el.checked) filters[el.dataset.supplierFilter] = el.value;
          return;
        }
        const value = el.value.trim();
        if (value) filters[el.dataset.supplierFilter] = value;
      });
      s.filters = filters;
    }

    async function refresh() {
      clearTimeout(s.timer);
      const request = ++s.request;
      const previous = { ...s };
      results.setAttribute("aria-busy", "true");
      error.hidden = true;
      try {
        const data = await fetchSuppliers();
        // Ignore responses from earlier requests or from a page that was replaced.
        if (request !== s.request || !form.isConnected) return;
        s.data = data;
        s.start = data.start;
        const focused = document.activeElement && results.contains(document.activeElement) ? document.activeElement : null;
        const focusSort = focused && focused.dataset.supplierSort;
        const focusId = focused && focused.id;
        results.innerHTML = supplierResults();
        bindResults();
        if (focusSort) results.querySelector(`[data-supplier-sort="${focusSort}"]`)?.focus();
        else if (focusId) {
          const el = results.querySelector("#" + focusId);
          if (el && !el.disabled) el.focus();
        }
      } catch (e) {
        if (request !== s.request || !form.isConnected) return;
        s.start = s.data.start;
        s.sort_by = previous.displayedSort || s.sort_by;
        s.sort_order = previous.displayedOrder || s.sort_order;
        s.limit = s.data.limit;
        error.textContent = e.message || "Could not load suppliers.";
        error.hidden = false;
      } finally {
        if (request === s.request) {
          results.removeAttribute("aria-busy");
          s.displayedSort = s.sort_by;
          s.displayedOrder = s.sort_order;
        }
      }
    }

    function bindResults() {
      results.querySelectorAll("[data-supplier-sort]").forEach((btn) => btn.onclick = () => {
        const key = btn.dataset.supplierSort;
        s.sort_order = s.sort_by === key && s.sort_order === "asc" ? "desc" : "asc";
        s.sort_by = key;
        readFilters();
        s.start = 0;
        refresh();
      });
      const prev = results.querySelector("#sup-prev");
      const next = results.querySelector("#sup-next");
      if (prev) prev.onclick = () => { readFilters(); s.start = Math.max(0, s.start - s.limit); refresh(); };
      if (next) next.onclick = () => { readFilters(); s.start = s.start + s.limit; refresh(); };
      const limit = results.querySelector("#sup-limit");
      if (limit) limit.onchange = () => { readFilters(); s.limit = Number(limit.value); s.start = 0; refresh(); };
    }

    s.displayedSort = s.sort_by;
    s.displayedOrder = s.sort_order;
    form.onsubmit = (e) => { e.preventDefault(); readFilters(); s.start = 0; refresh(); };
    form.querySelectorAll("select[data-supplier-filter], input[type=checkbox][data-supplier-filter]").forEach((el) => el.onchange = () => {
      readFilters(); s.start = 0; refresh();
    });
    form.querySelector("#sup-search").oninput = () => {
      clearTimeout(s.timer);
      s.timer = setTimeout(() => {
        if (!form.isConnected) return;
        readFilters(); s.start = 0; refresh();
      }, 300);
    };
    form.querySelector("#sup-clear").onclick = () => {
      form.querySelectorAll("[data-supplier-filter]").forEach((el) => {
        if (el.type === "checkbox") el.checked = false;
        else el.value = "";
      });
      s.filters = {}; s.start = 0; refresh();
    };
    bindResults();
  }

  async function tagsPage() {
    const rows = await call("retail_store.pos.catalog.list_tags");
    return `<div class="rs-page-head"><div><h1>Product tags</h1><p class="rs-page-desc">A list of all of your product tags.</p></div><button class="btn primary" id="open-tag">Add tag</button></div>
      <table><thead><tr><th>Name</th><th>Number of products</th></tr></thead>
      <tbody>${rows.map((r) => `<tr><td>${esc(r.name)}</td><td>${r.item_count}</td></tr>`).join("")}</tbody></table>`;
  }

  const giftCardState = { search: "", start: 0, limit: 50 };

  async function giftCardsPage() {
    const s = giftCardState;
    const d = await call("retail_store.pos.gift_cards.list_gift_cards", s);
    const rows = d.rows;
    s.start = d.start;
    const last = d.start + rows.length;
    return `<div class="rs-page-head"><div><h1>Gift cards</h1><p class="rs-page-desc">To sell a gift card, use Sell gift card on the <a href="/register">register</a>.${d.can_issue ? " Issue one here to give it out without a payment." : ""}</p></div>
        ${d.can_issue ? '<button class="btn primary" id="issue-gc">Issue gift card</button>' : ""}</div>
      <form id="gc-search-form" class="filters">
        <div><label for="gc-search">Search gift cards</label><input id="gc-search" placeholder="Enter a card number or customer" value="${esc(s.search)}"></div>
        <div><label>&nbsp;</label><button class="btn">Search</button></div>
      </form>
      <div class="supplier-pagination">
        <span role="status">${d.total ? `Showing ${d.start + 1}–${last} of ${d.total} gift cards` : s.search ? "No gift cards match your search." : "No gift cards yet."}</span>
        <div class="row-actions">
          <label for="gc-limit" class="supplier-inline-label">Rows per page</label>
          <select id="gc-limit">${[25, 50, 100].map((n) => `<option ${n === s.limit ? "selected" : ""}>${n}</option>`).join("")}</select>
          <button type="button" class="btn" id="gc-prev" ${d.start <= 0 ? "disabled" : ""}>Previous</button>
          <button type="button" class="btn" id="gc-next" ${last >= d.total ? "disabled" : ""}>Next</button>
        </div>
      </div>
      <table><thead><tr><th>Card</th><th>Status</th><th>Balance</th><th>Customer</th></tr></thead>
      <tbody>${rows.map((r) => `<tr><td>${esc(r.card_code)}</td><td>${esc(r.status)}</td><td>${money(r.current_balance)}</td><td>${esc(r.customer || "")}</td></tr>`).join("")}</tbody></table>`;
  }

  function bind() {
    bindSuppliers();
    root.querySelectorAll("[data-page]").forEach((btn) => btn.onclick = () => { state.page = btn.dataset.page; render(); });
    const search = root.querySelector("#search-btn");
    if (search) search.onclick = () => {
      state.filters = {
        search: val("#f-search"), item_group: val("#f-cat"), tag: val("#f-tag"),
        supplier: val("#f-sup"), brand: val("#f-brand"), channel_status: val("#f-status") || "Active",
        channel: val("#f-channel"), purchase_order: val("#f-po"),
      };
      state.start = 0;
      render();
    };
    const clear = root.querySelector("#clear-filters");
    if (clear) clear.onclick = () => { state.filters = { channel_status: "Active" }; state.start = 0; render(); };
    if (root.querySelector("#products-limit")) {
      const show = async (change) => {
        Object.assign(state, change);
        await render();
        const top = root.querySelector("#products-top");
        if (top) top.scrollIntoView();
      };
      root.querySelector("#products-limit").onchange = (e) => show({ limit: Number(e.target.value), start: 0 });
      root.querySelector("#products-prev").onclick = () => show({ start: Math.max(0, state.start - state.limit) });
      root.querySelector("#products-next").onclick = () => show({ start: state.start + state.limit });
    }
    const exp = root.querySelector("#export-btn");
    if (exp) exp.onclick = async () => {
      const data = await call("retail_store.pos.catalog.export_products", { filters: state.filters });
      const blob = new Blob([data.csv], { type: "text/csv" });
      const a = document.createElement("a");
      a.href = URL.createObjectURL(blob); a.download = data.filename; a.click();
    };
    const add = root.querySelector("#add-btn");
    if (add) add.onclick = () => editProduct();
    root.querySelectorAll(".open-product").forEach((link) => link.onclick = (e) => {
      // Ctrl, Cmd or Shift click opens a new tab or window, as on any link.
      if (e.ctrlKey || e.metaKey || e.shiftKey) return;
      e.preventDefault();
      openProduct(link.dataset.sku);
    });
    root.querySelectorAll(".product-row").forEach((row) => row.onclick = (e) => {
      if (e.target.closest("a, button") || String(window.getSelection())) return;
      row.querySelector(".open-product").click();
    });
    root.querySelectorAll(".edit-item").forEach((btn) => btn.onclick = () => editProduct(btn.dataset.sku));
    const imp = root.querySelector("#import-btn");
    if (imp) imp.onclick = async () => {
      const csv = await rsPrompt("Paste CSV with columns item_code,item_name,retail_price,barcode,brand,item_group,supplier", "", true);
      if (!csv) return;
      const result = await call("retail_store.pos.catalog.import_products", { csv_text: csv });
      rsAlert(`Created ${result.created}, updated ${result.updated}, skipped ${result.skipped}`);
      render();
    };
    const sp = root.querySelector("#save-promo");
    if (sp) sp.onclick = async () => {
      await call("retail_store.pos.catalog.save_promotion", { promotion: { title: val("#p-title"), discount_percentage: val("#p-pct"), coupon_code: val("#p-code") } });
      render();
    };
    const pb = root.querySelector("#save-pb");
    if (pb) pb.onclick = async () => { await call("retail_store.pos.catalog.save_price_book", { price_book: { price_list_name: val("#pb-name") } }); render(); };
    const openSimple = root.querySelector("#open-simple");
    if (openSimple) openSimple.onclick = async () => {
      const name = await rsPrompt(openSimple.dataset.field === "brand" ? "Brand name" : openSimple.dataset.field === "supplier_name" ? "Supplier name" : "Category name");
      if (!name) return;
      const payload = {}; payload[openSimple.dataset.field] = name;
      if (openSimple.dataset.field === "brand") payload.description = (await rsPrompt("Description")) || "";
      await call("retail_store.pos.catalog." + openSimple.dataset.method, { [openSimple.dataset.method.replace("save_", "")]: payload });
      render();
    };
    const openTag = root.querySelector("#open-tag");
    if (openTag) openTag.onclick = async () => {
      const tag = await rsPrompt("Tag name");
      if (!tag) return;
      await call("retail_store.pos.catalog.save_tag", { tag });
      render();
    };
    const gcForm = root.querySelector("#gc-search-form");
    if (gcForm) {
      const show = (change) => { Object.assign(giftCardState, change); return render(); };
      gcForm.onsubmit = (e) => { e.preventDefault(); show({ search: val("#gc-search").trim(), start: 0 }); };
      root.querySelector("#gc-limit").onchange = (e) => show({ limit: Number(e.target.value), start: 0 });
      root.querySelector("#gc-prev").onclick = () => show({ start: Math.max(0, giftCardState.start - giftCardState.limit) });
      root.querySelector("#gc-next").onclick = () => show({ start: giftCardState.start + giftCardState.limit });
    }
    const gc = root.querySelector("#issue-gc");
    if (gc) gc.onclick = issueGiftCard;
  }

  function issueGiftCard() {
    const host = document.createElement("div");
    host.id = "rs-dialog-host";
    host.innerHTML = `<div class="rs-overlay"><form class="rs-modal" role="dialog" aria-modal="true" aria-labelledby="gc-title">
      <h2 id="gc-title">Issue a gift card</h2>
      <p>No payment is taken. The value is recorded as a cost to the store.</p>
      <label class="rs-dialog-label" for="gc-code">Card number</label>
      <input class="form-control" id="gc-code" autocomplete="off" placeholder="Scan the QR code or type the number">
      <div id="gc-camera" style="margin-top:8px"></div>
      <p style="margin:8px 0"><button type="button" class="btn btn-default" id="gc-scan">Scan with the camera</button></p>
      <label class="rs-dialog-label" for="gc-amt">Value ($)</label>
      <input class="form-control" id="gc-amt" type="number" min="0.01" step="0.01" inputmode="decimal" placeholder="Enter value">
      <p id="gc-err" role="alert" style="color:var(--red-600, #c0392b);margin:8px 0 0"></p>
      <div class="rs-dialog-actions"><button type="button" class="btn btn-default" id="gc-cancel">Cancel</button><button class="btn btn-primary" id="gc-save">Issue gift card</button></div>
    </form></div>`;
    document.body.appendChild(host);
    const $ = (id) => host.querySelector("#" + id);
    const code = $("gc-code"), amount = $("gc-amt"), save = $("gc-save");
    let stopScan = null;
    const stop = () => { if (stopScan) stopScan(); stopScan = null; };
    const close = () => { stop(); host.remove(); };
    const refuse = (message, input) => { $("gc-err").textContent = message; input.focus(); };
    $("gc-cancel").onclick = close;
    host.onkeydown = (e) => { if (e.key === "Escape") close(); };
    code.oninput = amount.oninput = () => { $("gc-err").textContent = ""; };
    // A handheld scanner types the code and presses Enter.
    code.onkeydown = (e) => { if (e.key === "Enter") { e.preventDefault(); code.value = rsCardNumber(code.value); amount.focus(); } };
    $("gc-scan").onclick = () => { stop(); stopScan = rsScan($("gc-camera"), (text) => { code.value = rsCardNumber(text); amount.focus(); }); };
    host.querySelector("form").onsubmit = async (e) => {
      e.preventDefault();
      const number = rsCardNumber(code.value);
      if (!number) return refuse("Scan or type the card number.", code);
      if (!(Number(amount.value) > 0)) return refuse("Enter a value greater than 0.", amount);
      save.disabled = true;
      try {
        await call("retail_store.pos.gift_cards.issue_gift_card", { card_code: number, amount: amount.value });
      } catch (error) {
        save.disabled = false;
        refuse(error.message, code);
        return;
      }
      close();
      Object.assign(giftCardState, { search: "", start: 0 });
      await render();
    };
    code.focus();
  }

  async function editProduct(sku) {
    const current = sku ? await call("retail_store.pos.catalog.get_product", { item_code: sku }) : {};
    if (!sku && !state.boot.allow_add_product) { rsAlert("Add product is turned off until the cutover."); return; }
    const item_code = await rsPrompt("SKU / item code", current.item_code || "");
    if (!item_code) return;
    const item_name = await rsPrompt("Product name", current.item_name || item_code);
    const retail_price = await rsPrompt("Retail price", current.retail_price || "");
    await call("retail_store.pos.catalog.save_product", { product: { item_code, item_name, retail_price, brand: current.brand, item_group: current.item_group } });
    render();
  }

  function val(sel) { const el = root.querySelector(sel); return el ? el.value : ""; }
  window.addEventListener("unhandledrejection", (e) => { const message = (e.reason && e.reason.message) || "Something went wrong."; if (window.rsAlert) window.rsAlert(message); });
  window.addEventListener("popstate", showAddress);
  // A picture whose file is gone, or that this person may not see, becomes an empty tile.
  root.addEventListener("error", (e) => {
    if (e.target.tagName !== "IMG") return;
    const tile = document.createElement("span");
    tile.className = e.target.className + " rs-no-picture";
    e.target.replaceWith(tile);
  }, true);
  load().catch((e) => { root.innerHTML = "<p style='padding:24px'>" + esc(e.message) + "</p>"; });
})();
