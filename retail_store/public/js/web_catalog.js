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
  const state = { page: pages.includes(requested) ? requested : "products", boot: null, filters: { channel_status: "Active" }, rows: [], selected: {} };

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
    let body = "";
    if (page === "products") body = await productsPage();
    else if (page === "promotions") body = await promotionsPage();
    else if (page === "pricebooks") body = await priceBooksPage();
    else if (page === "brands") body = await simpleList("Brands", "retail_store.pos.catalog.list_brands", "brand", "save_brand");
    else if (page === "suppliers") body = await simpleList("Suppliers", "retail_store.pos.catalog.list_suppliers", "supplier_name", "save_supplier");
    else if (page === "tags") body = await tagsPage();
    else if (page === "categories") body = await simpleList("Product categories", "retail_store.pos.catalog.list_categories", "item_group_name", "save_category");
    else if (page === "giftcards") body = await giftCardsPage();
    root.innerHTML = `

      <main class="main">${body}</main>`;
    bind();
  }

  async function productsPage() {
    const data = await call("retail_store.pos.catalog.list_products", { filters: state.filters, limit: 100 });
    state.rows = data.rows || [];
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
        <div><label>Channel status</label><select id="f-status"><option>Active</option><option>Inactive</option><option>All</option></select></div>
        <div><label>Channel</label><select id="f-channel"><option value="">Any channel</option><option>In-store</option><option>Online</option></select></div>
        <div><label>Purchase order number</label><input id="f-po" placeholder="Enter order numbers" value="${esc(state.filters.purchase_order || "")}"></div>
      </div>
      <div class="row-actions">
        <button class="btn" id="clear-filters">Clear filters</button>
        <button class="btn primary" id="search-btn">Search</button>
      </div>
      <div class="row-actions"><span>Displaying ${state.rows.length} products</span><button class="btn" id="export-btn">Export list</button></div>
      <table>
        <thead><tr><th></th><th>Product</th><th>Brand</th><th>Supplier</th><th>Available to sell</th><th>Retail price</th><th>Channels</th><th>Created</th><th></th></tr></thead>
        <tbody>
          ${state.rows.map((r) => `<tr>
            <td><input type="checkbox" data-sku="${esc(r.item_code)}"></td>
            <td>${esc(r.item_name)}<div style="color:var(--text-muted);font-size:12px">${esc(r.item_code)}</div></td>
            <td>${esc(r.brand || "")}</td><td>${esc(r.supplier || "")}</td>
            <td>${r.available_to_sell}</td><td>${money(r.retail_price)}</td>
            <td>${esc(r.channels)}</td><td>${esc(r.created)}</td>
            <td><button class="btn edit-item" data-sku="${esc(r.item_code)}">Edit</button></td>
          </tr>`).join("")}
        </tbody>
      </table>`;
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

  async function tagsPage() {
    const rows = await call("retail_store.pos.catalog.list_tags");
    return `<div class="rs-page-head"><div><h1>Product tags</h1><p class="rs-page-desc">A list of all of your product tags.</p></div><button class="btn primary" id="open-tag">Add tag</button></div>
      <table><thead><tr><th>Name</th><th>Number of products</th></tr></thead>
      <tbody>${rows.map((r) => `<tr><td>${esc(r.name)}</td><td>${r.item_count}</td></tr>`).join("")}</tbody></table>`;
  }

  async function giftCardsPage() {
    const rows = await call("retail_store.pos.gift_cards.list_gift_cards");
    return `<div class="rs-page-head"><div><h1>Gift cards</h1></div></div>
      <div class="filters">
        <div><label>Card number</label><input id="gc-code"></div>
        <div><label>Amount</label><input id="gc-amt" type="number" step="0.01"></div>
      </div>
      <button class="btn primary" id="issue-gc">Issue gift card</button>
      <table><thead><tr><th>Card</th><th>Status</th><th>Balance</th><th>Customer</th></tr></thead>
      <tbody>${rows.map((r) => `<tr><td>${esc(r.card_code)}</td><td>${esc(r.status)}</td><td>${money(r.current_balance)}</td><td>${esc(r.customer || "")}</td></tr>`).join("")}</tbody></table>`;
  }

  function bind() {
    root.querySelectorAll("[data-page]").forEach((btn) => btn.onclick = () => { state.page = btn.dataset.page; render(); });
    const search = root.querySelector("#search-btn");
    if (search) search.onclick = () => {
      state.filters = {
        search: val("#f-search"), item_group: val("#f-cat"), tag: val("#f-tag"),
        supplier: val("#f-sup"), brand: val("#f-brand"), channel_status: val("#f-status") || "Active",
        channel: val("#f-channel"), purchase_order: val("#f-po"),
      };
      render();
    };
    const clear = root.querySelector("#clear-filters");
    if (clear) clear.onclick = () => { state.filters = { channel_status: "Active" }; render(); };
    const exp = root.querySelector("#export-btn");
    if (exp) exp.onclick = async () => {
      const data = await call("retail_store.pos.catalog.export_products", { filters: state.filters });
      const blob = new Blob([data.csv], { type: "text/csv" });
      const a = document.createElement("a");
      a.href = URL.createObjectURL(blob); a.download = data.filename; a.click();
    };
    const add = root.querySelector("#add-btn");
    if (add) add.onclick = () => editProduct();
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
    const gc = root.querySelector("#issue-gc");
    if (gc) gc.onclick = async () => { await call("retail_store.pos.gift_cards.issue_gift_card", { card_code: val("#gc-code"), amount: val("#gc-amt") }); render(); };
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
  load().catch((e) => { root.innerHTML = "<p style='padding:24px'>" + esc(e.message) + "</p>"; });
})();
