/* Web register at /register. Till layout, Frappe theme tokens. */
(function () {
  const root = document.getElementById("rs-register");
  const csrf = root.dataset.csrf;
  const DEVICE_KEY = "retail_web_pos_device_id";
  const state = {
    boot: null,
    page: "sell",
    cart: emptyCart(),
    priced: null,
    parked: [],
    noteOpen: false,
    modal: null,
    history: { filters: {}, start: 0, limit: 10, data: { rows: [], total: 0 }, tab: "all", expanded: null },
    close: { cashMode: "denom", counts: {}, cashTotal: "", counted: {}, note: "" },
    payAmount: "",
  };

  function emptyCart() {
    return {
      items: [], customer: null, customer_name: null, remarks: "", coupon_code: "",
      additional_discount_percentage: 0, discount_amount: 0, taxes_and_charges: undefined,
      payments: [], name: null, park_note: "", pricing_rule: null, pricing_rule_title: null,
      discount_log: [], expanded: null,
    };
  }
  function deviceId() {
    let id = localStorage.getItem(DEVICE_KEY);
    if (!id) { id = "dev-" + Math.random().toString(36).slice(2) + Date.now(); localStorage.setItem(DEVICE_KEY, id); }
    return id;
  }
  function showRegisterError(message) {
    let bar = document.getElementById("rs-global-error");
    if (!bar) {
      bar = document.createElement("div");
      bar.id = "rs-global-error";
      bar.setAttribute("role", "alert");
      bar.style.cssText = "position:fixed;left:16px;right:16px;bottom:16px;z-index:9999;background:#fff4f2;color:#8a1c13;border:1px solid #e0a9a2;padding:12px 16px;border-radius:8px;font-weight:600";
      document.body.appendChild(bar);
    }
    bar.textContent = message || "Request failed";
    bar.hidden = false;
  }

  async function call(method, args) {
    const res = await fetch("/api/method/" + method, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Frappe-CSRF-Token": csrf },
      body: JSON.stringify(args || {}),
    });
    const data = await res.json();
    if (!res.ok || data.exc || data.exception) {
      let msg = "Request failed";
      try {
        const parsed = JSON.parse(data._server_messages || "[]").map((m) => JSON.parse(m).message).filter(Boolean);
        if (parsed.length) msg = parsed.join(" ");
        else if (data.message && typeof data.message === "string") msg = data.message;
        else if (data.exception) msg = String(data.exception).split(":").slice(1).join(":").trim() || String(data.exception);
      } catch (e) {
        if (data.exception) msg = String(data.exception);
      }
      const clean = msg.replace(/<[^>]+>/g, "");
      showRegisterError(clean);
      throw new Error(clean);
    }
    return data.message;
  }
  const money = (v) => (Number(v) || 0).toLocaleString("en-CA", { style: "currency", currency: (state.boot && state.boot.currency) || "CAD" });
  const esc = (v) => String(v == null ? "" : v).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const cartEmpty = () => !state.cart.items.length;
  const itemCount = () => state.cart.items.reduce((n, i) => n + Number(i.qty || 0), 0);

  function cartPayload() {
    return {
      ...state.cart,
      pos_profile: state.boot.pos_profile,
      device_id: deviceId(),
      customer: state.cart.customer || state.boot.customer,
    };
  }

  async function price() {
    if (cartEmpty()) { state.priced = { items: [], grand_total: 0, net_total: 0, taxes: [], item_count: 0 }; render(); return; }
    state.priced = await call("retail_store.pos.register.price_cart", { cart: cartPayload() });
    render();
  }

  async function refreshParked() {
    if (!state.boot.pos_profile) { state.parked = []; return; }
    state.parked = await call("retail_store.pos.register.list_parked", { pos_profile: state.boot.pos_profile, device_id: deviceId() });
  }

  async function boot() {
    state.boot = await call("retail_store.pos.register.get_boot");
    if (state.boot.taxes_and_charges) state.cart.taxes_and_charges = state.boot.taxes_and_charges;
    await refreshParked();
    const view = new URLSearchParams(location.search).get("view");
    if (view && ["sell", "open", "history", "cash"].includes(view)) state.page = view;
    else if (!state.boot.shift) state.page = "open";
    render();
    if (state.page === "open") loadOpenClose();
    if (state.page === "history") loadHistory().then(render);
    if (state.page === "cash") loadCash();
  }

  function render() {
    if (!state.boot) { root.innerHTML = "<p style='padding:24px'>Loading register…</p>"; return; }
    if (state.page === "pay") { root.innerHTML = payScreen(); bind(); formatMoneyInputs(); return; }
    const profile = state.boot.pos_profile ? ('<p class="rs-profile-sub">' + esc(state.boot.pos_profile) + '</p>') : '';
    const badge = '<span class="rs-status-badge ' + (state.boot.shift ? 'open' : 'closed') + '">' + (state.boot.shift ? 'Open' : 'Closed') + '</span>';
    root.innerHTML = profile + badge + `
      ${state.page === "sell" ? sellView() : `<section class="rs-page">${pageView()}</section>`}
      ${state.modal ? modalView() : ""}`;
    bind();
    formatMoneyInputs();
  }

  function registerIsOpen() {
    return !!(state.boot && state.boot.shift);
  }

  function sellView() {
    const p = state.priced || {};
    const parkedCount = state.parked.length;
    const closed = !registerIsOpen();
    return `
      <div class="rs-main">
        <section class="rs-sell">
          <div class="rs-top">
            <strong>Search for products</strong>
            <div class="actions">
              <button class="rs-link" id="retrieve" ${parkedCount ? "" : "disabled"}>Retrieve sale</button>
              <button class="rs-link" id="park" ${cartEmpty() ? "disabled" : ""}>Park sale</button>
              <button class="rs-link" id="more">More actions…</button>
            </div>
          </div>
          ${closed ? `<div class="rs-banner">Open the register before selling. <button class="rs-btn primary" id="go-open">Open register</button></div>` : ""}
          <div class="rs-search">
            <input id="search" placeholder="Start typing or scanning" autocomplete="off" ${closed ? "disabled" : ""}>
            <span class="kbd" title="Shortcut S"><svg class="rs-ico" viewBox="0 0 24 24" aria-hidden="true"><circle cx="11" cy="11" r="7" fill="none" stroke="currentColor" stroke-width="2"/><path d="M20 20l-3.5-3.5" fill="none" stroke="currentColor" stroke-width="2"/></svg></span>
          </div>
          <div id="results" class="rs-results" hidden></div>
          <div class="rs-tiles">
            ${(state.boot.quick_tiles || []).map((t) => `<button class="rs-tile" data-item="${esc(t.item)}">${esc(t.label)}</button>`).join("")}
          </div>
        </section>
        <aside class="rs-cart">
          <div class="customer" style="position:relative">
            <input id="customer" placeholder="Add a customer" value="${esc(state.cart.customer_name || "")}">
            <span class="kbd" title="Shortcut C" style="position:absolute;right:8px;top:8px"><svg class="rs-ico" viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="8" r="4" fill="none" stroke="currentColor" stroke-width="2"/><path d="M4 20c1.5-4 14.5-4 16 0" fill="none" stroke="currentColor" stroke-width="2"/></svg></span>
            <div id="cust-results"></div>
          </div>
          <div class="rs-lines">
            ${state.cart.items.map((i, idx) => `<div class="rs-line">
              <button class="rs-link" data-expand-line="${idx}">${state.cart.expanded === idx ? "▾" : "▸"}</button>
              <span>${i.qty}</span><span>${esc(i.item_name || i.item_code)}</span><span>${money(i.rate * i.qty)}</span>
              <button class="rs-link" data-del="${idx}">🗑</button>
              ${state.cart.expanded === idx ? `<div class="rs-line-detail">
                <div class="rs-tabs"><button class="active">Details</button></div>
                <div class="qty">Quantity
                  <button class="rs-btn" data-qty="${idx}" data-step="-1">−</button>
                  <input data-qty-input="${idx}" type="number" min="1" value="${i.qty}" style="width:56px">
                  <button class="rs-btn" data-qty="${idx}" data-step="1">+</button>
                </div>
                <p>Price ${money(i.rate)} · Discount ${i.discount_percentage || 0}%</p>
                <label>Note</label>
                <input data-line-note="${idx}" placeholder="Enter a note" value="${esc(i.note || "")}">
              </div>` : ""}
            </div>`).join("")}
          </div>
          <div class="rs-footer">
            <div class="rs-add">
              <strong class="rs-add-label" title="Add"><svg class="rs-ico" viewBox="0 0 24 24" aria-hidden="true"><path d="M12 5v14M5 12h14" fill="none" stroke="currentColor" stroke-width="2"/></svg></strong>
              <div class="links">
                <button class="rs-link" id="discount">Discount</button>
                <button class="rs-link" id="promo">Promo code</button>
                <button class="rs-link" id="note-toggle">Note</button>
                <button class="rs-link" id="discard" ${cartEmpty() ? "disabled" : ""}>Discard sale</button>
              </div>
            </div>
            ${state.noteOpen || state.cart.remarks ? `<div class="rs-note">
              <label>Note</label>
              <div class="help">Customers will be able to see this note on their receipt</div>
              <textarea id="sale-note" placeholder="Enter a note about this sale">${esc(state.cart.remarks || "")}</textarea>
            </div>` : ""}
            <div class="rs-total-row"><span>Subtotal</span><span>${money(p.net_total || 0)}</span></div>
            ${(state.cart.additional_discount_percentage || state.cart.discount_amount || state.cart.pricing_rule_title || state.cart.coupon_code) ? `<div class="rs-total-row"><button class="link" id="discount">${esc(state.cart.pricing_rule_title || "Discount")}</button><span>-${money(p.discount_amount || 0)}</span></div>` : ""}
            ${(p.taxes || []).map((t) => `<div class="rs-total-row"><button class="link" id="tax-pick">Tax ${esc(t.description || "")}</button><span>${money(t.tax_amount)}</span></div>`).join("") || `<div class="rs-total-row"><button class="link" id="tax-pick">Tax</button><span>${money(0)}</span></div>`}
            <button class="rs-pay" id="pay" ${cartEmpty() || !registerIsOpen() ? "disabled" : ""}><span>Pay ${itemCount()} item${itemCount() === 1 ? "" : "s"}</span><span>${money(p.grand_total || 0)}</span></button>
          </div>
        </aside>
      </div>`;
  }

  function pageView() {
    if (state.page === "open") return `<h1>${state.boot.shift ? "Close register" : "Open register"}</h1><div id="open-close">Loading…</div>`;
    if (state.page === "history") return historyView();
    if (state.page === "cash") return `<h1>Cash management</h1><div id="cash-box">Loading…</div>`;
    if (state.page === "display") return `<h1>Customer display</h1>
      <div class="rs-banner">Pair a device to allow your customers to see a real-time breakdown of their purchase at the point of sale.</div>
      <p>Use your own display. Open this page on the customer-facing screen:</p>
      <p><a class="rs-btn primary" href="/register-display" target="_blank">Open customer display</a></p>`;
    return "";
  }


  function siteDateFormat() {
    return (state.boot && state.boot.date_format) || (window.frappe && frappe.boot && frappe.boot.sysdefaults && frappe.boot.sysdefaults.date_format) || "yyyy-mm-dd";
  }
  function formatSiteDate(value) {
    if (!value) return "";
    const raw = String(value).slice(0, 10);
    const parts = raw.split("-");
    if (parts.length !== 3) return raw;
    const fmt = siteDateFormat();
    return fmt.replace("yyyy", parts[0]).replace("mm", parts[1]).replace("dd", parts[2]);
  }
  function formatSiteTime(value) {
    if (!value) return "";
    return String(value).split(".")[0];
  }
  function optionList(values, selected) {
    const opts = ['<option value="">All</option>'].concat((values || []).map((v) => `<option value="${esc(v)}" ${v === selected ? "selected" : ""}>${esc(v)}</option>`));
    return opts.join("");
  }
  function canReturnSale(r) {
    if (Number(r.is_return)) return false;
    if (Number(r.grand_total) < 0) return false;
    if ((r.status_label || "") === "Returned") return false;
    return true;
  }

  function historyView() {
    const h = state.history;
    const d = h.data || { rows: [], total: 0 };
    const page = Math.floor(h.start / h.limit) + 1;
    const pages = Math.max(1, Math.ceil((d.total || 0) / h.limit));
    return `
      <h1>Sales history</h1>
      <div class="rs-toggle" style="margin-bottom:12px">
        <button data-tab="all" class="${h.tab === "all" ? "active" : ""}">All</button>
        <button data-tab="return" class="${h.tab === "return" ? "active" : ""}">Process return</button>
        <button data-tab="continue" class="${h.tab === "continue" ? "active" : ""}">Continue sale</button>
      </div>
      ${h.tab === "continue" ? parkedList() : `
      <div class="filters" style="display:grid;grid-template-columns:repeat(4,1fr);gap:8px">
        <div><label>Date from</label><input type="text" id="h-from" placeholder="${esc(siteDateFormat())}" value="${esc(h.filters.from_date || "")}"></div>
        <div><label>Date to</label><input type="text" id="h-to" placeholder="${esc(siteDateFormat())}" value="${esc(h.filters.to_date || "")}"></div>
        <div><label>Time from</label><input type="time" id="h-tfrom" value="${esc(h.filters.from_time || "")}"></div>
        <div><label>Time to</label><input type="time" id="h-tto" value="${esc(h.filters.to_time || "")}"></div>
        <div><label>Customer</label><input id="h-cust" placeholder="Enter a customer" value="${esc(h.filters.customer || "")}"></div>
        <div><label>Receipt or note</label><input id="h-note" placeholder="Enter a receipt or note" value="${esc(h.filters.receipt_or_note || "")}"></div>
        <div><label>Register</label><select id="h-profile">${optionList(d.registers, h.filters.pos_profile)}</select></div>
        <div><label>Sold by</label><select id="h-sold">${optionList(d.sold_by, h.filters.sold_by)}</select></div>
        <div><label>Status</label><select id="h-status">${optionList(["Completed", "Returned", "Unpaid"], h.filters.status)}</select></div>
        <div><label>Payment method</label><select id="h-pay">${optionList(d.payment_methods, h.filters.payment_method)}</select></div>
        <div><label>Warehouse</label><select id="h-wh">${optionList(d.warehouses, h.filters.warehouse)}</select></div>
      </div>
      <div style="margin:8px 0;display:flex;gap:8px;justify-content:flex-end">
        <button class="rs-btn" id="h-clear">Clear filters</button>
        <button class="rs-btn primary" id="h-search">Search</button>
      </div>
      <div style="display:flex;justify-content:space-between"><span>Displaying ${d.rows.length} of ${d.total} sales</span><button class="rs-link" id="h-export">Export list</button></div>
      <table class="rs-table">
        <thead><tr><th></th><th>Receipt</th><th>Customer</th><th>Sold by</th><th>Note</th><th>Sale total</th><th>Status</th><th></th></tr></thead>
        <tbody>
          ${d.rows.map((r) => `<tr>
            <td><button class="rs-link" data-expand="${esc(r.doctype)}:${esc(r.name)}">▸</button></td>
            <td>${esc(r.name)}<div>${esc(formatSiteDate(r.posting_date))} ${esc(formatSiteTime(r.posting_time))}</div></td>
            <td>${esc(r.customer_name || "")}<div>${esc(r.email || "")} ${esc(r.phone || "")}</div></td>
            <td>${esc(r.owner)}<div>${esc(r.outlet || "")}</div></td>
            <td>${esc(r.remarks || "")}</td>
            <td>${money(r.grand_total)}</td>
            <td>${esc(r.status_label || r.status)}</td>
            <td>${canReturnSale(r) ? `<button class="rs-btn" data-return="${esc(r.doctype)}:${esc(r.name)}">Return</button>` : ""}</td>
          </tr>
          ${h.expanded === r.doctype + ":" + r.name ? `<tr><td colspan="8">
            <div class="rs-tabs"><button class="active">Sale details</button></div>
            <p>${esc(formatSiteDate(r.posting_date))} ${esc(formatSiteTime(r.posting_time))} · ${esc(r.customer_name || "No customer")} · Sold by ${esc(r.owner)} · ${money(r.grand_total)} · ${esc(r.status_label || "")}</p>
            ${(r.items || []).map((i) => `<div>${esc(i.qty)} &nbsp; ${esc(i.item_name)} @ ${money(i.rate)} <span style="float:right">${money(i.amount)}</span></div>`).join("")}
            <p><strong>Note</strong><br>${esc(r.remarks || "")}</p>
            <div class="rs-total-row"><span>Subtotal</span><span>${money(r.net_total || r.grand_total)}</span></div>
            <div class="rs-total-row"><span>SALE TOTAL</span><span>${money(r.grand_total)}</span></div>
            ${(r.payments || []).map((p) => `<div class="rs-total-row"><span>${esc(p.mode_of_payment)}</span><span>${money(p.amount)}</span></div>`).join("")}
            <div class="rs-total-row"><span>Balance</span><span>${money(r.outstanding_amount || 0)}</span></div>
            <p>${canReturnSale(r) ? `<button class="rs-btn primary" data-return="${esc(r.doctype)}:${esc(r.name)}">Return items</button>` : ""}
            <button class="rs-btn" onclick="window.print()">Print receipt</button></p>
          </td></tr>` : ""}`).join("")}
        </tbody>
      </table>
      <div style="margin-top:12px;display:flex;gap:8px;align-items:center">
        <button class="rs-btn" id="h-prev" ${h.start <= 0 ? "disabled" : ""}>Previous</button>
        <span>Page ${page} of ${pages}</span>
        <button class="rs-btn" id="h-next" ${h.start + h.limit >= d.total ? "disabled" : ""}>Next</button>
      </div>`}`;
  }

  function parkedList() {
    if (!state.parked.length) return "<p>No parked sales on this browser for the current session.</p>";
    return state.parked.map((p) => `<div class="rs-banner">
      <strong>${esc(p.park_note || p.name)}</strong> · ${esc(p.modified)} · ${money(p.grand_total)}
      <div>${(p.items || []).map((i) => `${esc(i.qty)} × ${esc(i.item_name)}`).join(", ")}</div>
      <button class="rs-btn primary" data-retrieve="${esc(p.name)}">Continue sale</button>
    </div>`).join("");
  }

  function payScreen() {
    const p = state.priced || {};
    const modes = (state.boot.modes || []).filter((m) => !m.hidden);
    const hasCustomer = !!(state.cart.customer && state.cart.customer !== state.boot.customer);
    return `<div class="rs-pay-screen">
      <section class="rs-pay-left">
        <button class="rs-link" id="back-cart">← Sale</button>
        ${(p.items || []).map((i) => `<div class="rs-total-row"><span>${i.qty} &nbsp; ${esc(i.item_name)}</span><span>${money(i.amount)}</span></div>`).join("")}
        <div class="rs-total-row"><span>Subtotal</span><span>${money(p.net_total)}</span></div>
        ${(p.taxes || []).map((t) => `<div class="rs-total-row"><span>Tax ${esc(t.description || "")}</span><span>${money(t.tax_amount)}</span></div>`).join("")}
        <div class="rs-total-row"><strong>SALE TOTAL ${p.item_count || itemCount()} item</strong><strong>${money(p.grand_total)}</strong></div>
        ${(state.cart.payments || []).map((pay) => `<div class="rs-total-row"><span>${esc(pay.mode_of_payment)}</span><span>${money(pay.amount)}</span></div>`).join("")}
        <div class="rs-total-row"><span>Balance</span><span>${money((p.grand_total || 0) - (state.cart.payments || []).reduce((n, x) => n + Number(x.amount), 0))}</span></div>
      </section>
      <section class="rs-pay-right">
        <div class="rs-top"><h1>Pay</h1></div>
        <input id="pay-amount" type="number" step="0.01" value="${esc(Number(state.payAmount || p.remaining || p.grand_total || 0).toFixed(2))}" style="text-align:right;font-size:22px;font-weight:700">
        <p>Edit to make a partial payment</p>
        <div class="rs-modes" style="margin-top:16px">
          ${modes.map((m) => `<button data-mode="${esc(m.mode_of_payment)}" data-cash="${m.is_cash ? 1 : 0}" data-card="${m.is_card ? 1 : 0}" data-gift="${m.is_gift_card || m.is_expired_gift_card ? 1 : 0}">${m.n} - ${esc(m.mode_of_payment).toUpperCase()}</button>`).join("")}
        </div>
        <p style="margin-top:16px">Add a customer to pay with the following options:</p>
        <div class="rs-modes">
          <button data-special="loyalty" ${hasCustomer ? "" : "disabled"}>Loyalty</button>
          <button data-special="layaway" ${hasCustomer ? "" : "disabled"}>Layaway</button>
          <button data-special="credit" ${hasCustomer ? "" : "disabled"}>Store credit</button>
          <button data-special="account" ${hasCustomer ? "" : "disabled"}>On account</button>
        </div>
      </section>
    </div>${state.modal ? modalView() : ""}`;
  }

  function modalView() {
    const m = state.modal;
    if (m.type === "park") return overlay(`<h2>Park this sale with a note</h2>
      <p>Add a note so the next person who continues this sale can identify it.</p>
      <input id="park-note" placeholder="Enter a note">
      <div class="row"><button class="rs-btn primary" id="park-confirm">Park sale</button></div>`);
    if (m.type === "retrieve") return overlay(`<h2>Retrieve sale</h2>${parkedList()}`);
    if (m.type === "discount") return overlay(`<h2>Add discount</h2>
      <div class="rs-disc-list">
        ${(m.rules || []).map((r) => `<button class="rs-btn" data-rule="${esc(r.name)}">${esc(r.title)}${r.discount_percentage ? " · " + r.discount_percentage + "%" : ""}${r.coupon_code ? " · " + esc(r.coupon_code) : ""}</button>`).join("") || "<p>No predefined discounts for this customer.</p>"}
      </div>
      <p>Or enter a discount</p>
      <div class="rs-seg"><button data-dtype="%" class="${m.kind !== "$" ? "active" : ""}">%</button><button data-dtype="$" class="${m.kind === "$" ? "active" : ""}">$</button></div>
      <input id="disc-val" type="number" step="0.01" value="${esc(m.value || "")}" placeholder="${m.kind === "$" ? "$" : "%"}">
      <button class="rs-link" id="disc-clear">🗑</button>
      <p>This discount will be applied to all items</p>
      <p>Max for your role: ${state.boot.discount_limit == null ? "no limit" : state.boot.discount_limit + "%"}</p>
      <div class="rs-error" id="disc-err"></div>
      <div class="row"><button class="rs-btn" id="modal-close">Cancel</button><button class="rs-btn primary" id="disc-add">Add</button></div>`);
    if (m.type === "customer") return overlay(`<h2>Add customer</h2>
      <div class="rs-tabs">
        ${["contact","address","additional","settings"].map((t) => `<button data-cust-tab="${t}" class="${(m.tab || "contact") === t ? "active" : ""}">${t === "contact" ? "Contact information" : t === "address" ? "Addresses" : t === "additional" ? "Additional information" : "Customer settings"}</button>`).join("")}
      </div>
      ${(m.tab || "contact") === "contact" ? `<div class="rs-form-grid">
        <div><label>First name</label><input id="c-first" placeholder="Enter a first name" value="${esc(m.first || "")}"></div>
        <div><label>Last name</label><input id="c-last" placeholder="Enter a last name"></div>
        <div><label>Company name</label><input id="c-company" placeholder="Enter a company name"></div>
        <div><label>Email</label><input id="c-email" placeholder="Enter an email"></div>
        <div><label>Contact number</label><input id="c-mobile" placeholder="Enter a mobile number"></div>
        <div><label>Customer group</label><select id="c-group">${(m.groups || []).map((g) => `<option>${esc(g)}</option>`).join("")}</select></div>
      </div>
      <p class="help">Add an email address to this profile so you can send your customer digital receipts and promotional emails.</p>` : ""}
      ${m.tab === "address" ? `<div class="rs-form-grid">
        <div><label>Street address</label><input id="c-street" placeholder="Start entering an address..."></div>
        <div><label>City</label><input id="c-city" placeholder="Enter a city" value="Calgary"></div>
        <div><label>Province</label><input id="c-state" placeholder="Select a province" value="AB"></div>
        <div><label>Postcode</label><input id="c-pin" placeholder="Enter a postcode"></div>
        <div><label>Country</label><input id="c-country" value="Canada"></div>
      </div>` : ""}
      ${m.tab === "additional" ? `<div><label>Note</label><textarea id="c-note" placeholder="Enter a note for this customer"></textarea></div>` : ""}
      ${m.tab === "settings" ? `<p>Loyalty follows the customer's Loyalty Program in ERPNext after the customer is saved.</p>` : ""}
      <div class="rs-error" id="cust-err"></div>
      <div class="row"><button class="rs-btn primary" id="cust-save">Add new customer</button></div>`);
    if (m.type === "promo") return overlay(`<h2>Add promo code</h2>
      <input id="promo-code" placeholder="🔑 Promo code">
      <div class="rs-error" id="promo-err"></div>
      <div class="row"><button class="rs-btn" id="modal-close">Cancel</button><button class="rs-btn primary" id="promo-add" disabled>Add</button></div>`);
    if (m.type === "tax") return overlay(`<h2>Sales tax</h2>
      <select id="tax-template"><option value="">Tax exempt</option>
        ${(state.boot.tax_templates || []).map((t) => `<option value="${esc(t.name)}" ${state.cart.taxes_and_charges === t.name ? "selected" : ""}>${esc(t.title || t.name)}</option>`).join("")}
      </select>
      <div class="row"><button class="rs-btn" id="modal-close">Cancel</button><button class="rs-btn primary" id="tax-apply">Apply</button></div>`);
    if (m.type === "cash") return overlay(`<h2>Cash</h2>
      <p>Amount to pay</p><h2>${money(m.due.cash_due)}</h2>
      ${m.due.direction ? `<p>Rounded ${m.due.direction} from ${money(m.due.grand_total)}</p>` : ""}
      <label>Amount given by customer</label>
      <input id="cash-given" type="number" step="0.01">
      <div class="rs-quick">
        <button class="rs-btn" data-given="${m.due.cash_due}">Exact ${money(m.due.cash_due)}</button>
        ${[1,5,10,20,50,100].filter((n) => n >= m.due.cash_due || n >= 5).slice(0, 5).map((n) => `<button class="rs-btn" data-given="${n}">${money(n)}</button>`).join("")}
      </div>
      <p id="cash-change"></p>
      <div class="row"><button class="rs-btn" id="modal-close">Cancel</button><button class="rs-btn primary" id="cash-confirm">Confirm</button></div>`);
    if (m.type === "more") return overlay(`<h2>More actions</h2>
      <p><button class="rs-btn" id="discard" ${cartEmpty() ? "disabled" : ""}>Discard sale</button></p>
      <p><button class="rs-btn" id="print-last">Print receipt</button></p>`);
    if (m.type === "gift") return overlay(`<h2>Gift card</h2><input id="gift-code" placeholder="Card number">
      <div class="row"><button class="rs-btn" id="modal-close">Cancel</button><button class="rs-btn primary" id="gift-ok">Redeem</button></div>`);
    return "";
  }
  function overlay(inner) {
    return `<div class="rs-overlay"><div class="rs-modal"><button class="x" id="modal-close">×</button>${inner}</div></div>`;
  }

  function bind() {
    root.querySelectorAll("[data-page]").forEach((b) => b.onclick = async () => {
      if (b.dataset.page === "display") { window.open("/register-display", "_blank"); return; }
      state.page = b.dataset.page; state.modal = null;
      if (state.page === "history") await loadHistory();
      render();
      if (state.page === "open") loadOpenClose();
      if (state.page === "cash") loadCash();
    });
    const search = root.querySelector("#search");
    if (search) {
      search.oninput = debounce(async () => {
        const q = search.value.trim();
        const box = root.querySelector("#results");
        if (!q) { box.hidden = true; return; }
        const rows = await call("retail_store.pos.register.search_items", { query: q, pos_profile: state.boot.pos_profile });
        if (rows.length === 1 && (q === rows[0].item_code || q.length >= 8)) { addItem(rows[0]); search.value = ""; box.hidden = true; return; }
        box.hidden = false;
        box.innerHTML = rows.map((r) => `<button data-add="${esc(r.item_code)}"><span>${esc(r.item_name)}<small style="display:block;color:var(--rs-muted)">${esc(r.item_code)}</small></span><span>${money(r.rate)}</span></button>`).join("");
        box.querySelectorAll("[data-add]").forEach((btn) => btn.onclick = async () => {
          addItem(await call("retail_store.pos.register.get_item", { item_code: btn.dataset.add, pos_profile: state.boot.pos_profile }));
          search.value = ""; box.hidden = true;
        });
      }, 200);
      search.onkeydown = (e) => { if (e.key === "Enter") search.oninput(); };
    }
    root.querySelectorAll(".rs-tile").forEach((t) => t.onclick = async () => addItem(await call("retail_store.pos.register.get_item", { item_code: t.dataset.item, pos_profile: state.boot.pos_profile })));
    root.querySelectorAll("[data-del]").forEach((b) => b.onclick = () => { state.cart.items.splice(Number(b.dataset.del), 1); price(); });
    root.querySelectorAll("[data-expand-line]").forEach((b) => b.onclick = () => { const i = Number(b.dataset.expandLine); state.cart.expanded = state.cart.expanded === i ? null : i; render(); });
    root.querySelectorAll("[data-qty]").forEach((b) => b.onclick = () => {
      const i = Number(b.dataset.qty); state.cart.items[i].qty = Math.max(1, Number(state.cart.items[i].qty) + Number(b.dataset.step)); price();
    });
    root.querySelectorAll("[data-qty-input]").forEach((inp) => inp.onchange = () => { state.cart.items[Number(inp.dataset.qtyInput)].qty = Math.max(1, Number(inp.value || 1)); price(); });
    root.querySelectorAll("[data-line-note]").forEach((inp) => inp.onchange = () => { state.cart.items[Number(inp.dataset.lineNote)].note = inp.value; });
    const park = root.querySelector("#park"); if (park) park.onclick = () => { state.modal = { type: "park" }; render(); };
    const retrieve = root.querySelector("#retrieve"); if (retrieve) retrieve.onclick = () => { state.modal = { type: "retrieve" }; render(); };
    const more = root.querySelector("#more"); if (more) more.onclick = () => { state.modal = { type: "more" }; render(); };
    const discount = root.querySelector("#discount"); if (discount) discount.onclick = async () => {
      const rules = await call("retail_store.pos.register_discounts.list_selectable_discounts", { pos_profile: state.boot.pos_profile, customer: state.cart.customer || state.boot.customer });
      state.modal = { type: "discount", kind: "%", value: state.cart.additional_discount_percentage || "", rules };
      render();
    };
    const promo = root.querySelector("#promo"); if (promo) promo.onclick = () => { state.modal = { type: "promo" }; render(); };
    const noteToggle = root.querySelector("#note-toggle"); if (noteToggle) noteToggle.onclick = () => { state.noteOpen = !state.noteOpen; render(); };
    const note = root.querySelector("#sale-note"); if (note) note.onchange = () => { state.cart.remarks = note.value; price(); };
    root.querySelectorAll("#discard").forEach((b) => b.onclick = discardSale);
    const taxPick = root.querySelector("#tax-pick"); if (taxPick) taxPick.onclick = () => { state.modal = { type: "tax" }; render(); };
    const goOpen = root.querySelector("#go-open"); if (goOpen) goOpen.onclick = () => { state.page = "open"; render(); loadOpenClose(); };
    const pay = root.querySelector("#pay"); if (pay) pay.onclick = async () => {
      if (!registerIsOpen()) { state.page = "open"; render(); loadOpenClose(); return; }
      await price(); state.page = "pay"; state.payAmount = ""; render();
    };
    const back = root.querySelector("#back-cart"); if (back) back.onclick = () => { state.page = "sell"; render(); };
    const payAmount = root.querySelector("#pay-amount"); if (payAmount) payAmount.onchange = () => { state.payAmount = payAmount.value; };
    root.querySelectorAll("[data-mode]").forEach((b) => b.onclick = () => takeMode(b));
    root.querySelectorAll("[data-special]").forEach((b) => b.onclick = () => takeSpecial(b.dataset.special));
    const close = root.querySelector("#modal-close"); if (close) close.onclick = () => { state.modal = null; render(); };
    const parkConfirm = root.querySelector("#park-confirm"); if (parkConfirm) parkConfirm.onclick = doPark;
    root.querySelectorAll("[data-retrieve]").forEach((b) => b.onclick = () => doRetrieve(b.dataset.retrieve));
    root.querySelectorAll("[data-dtype]").forEach((b) => b.onclick = () => { state.modal.kind = b.dataset.dtype; render(); });
    const discAdd = root.querySelector("#disc-add"); if (discAdd) discAdd.onclick = applyDiscount;
    const discClear = root.querySelector("#disc-clear"); if (discClear) discClear.onclick = () => {
      state.cart.additional_discount_percentage = 0; state.cart.discount_amount = 0;
      state.cart.pricing_rule = null; state.cart.pricing_rule_title = null; state.cart.coupon_code = "";
      state.cart.discount_log = []; state.modal = null; price();
    };
    root.querySelectorAll("[data-rule]").forEach((b) => b.onclick = async () => {
      try {
        const priced = await call("retail_store.pos.register_discounts.apply_selectable_discount", { cart: cartPayload(), pricing_rule: b.dataset.rule });
        Object.assign(state.cart, priced.cart || {});
        state.priced = priced; state.modal = null; render();
      } catch (e) { const err = root.querySelector("#disc-err"); if (err) err.textContent = e.message; else rsAlert(e.message); }
    });
    root.querySelectorAll("[data-cust-tab]").forEach((b) => b.onclick = () => { state.modal.tab = b.dataset.custTab; render(); });
    const custSave = root.querySelector("#cust-save"); if (custSave) custSave.onclick = saveNewCustomer;
    const promoInput = root.querySelector("#promo-code");
    const promoAdd = root.querySelector("#promo-add");
    if (promoInput && promoAdd) {
      promoInput.oninput = () => { promoAdd.disabled = !promoInput.value.trim(); };
      promoAdd.onclick = applyPromo;
    }
    const taxApply = root.querySelector("#tax-apply"); if (taxApply) taxApply.onclick = () => { state.cart.taxes_and_charges = root.querySelector("#tax-template").value; state.modal = null; price(); };
    root.querySelectorAll("[data-given]").forEach((b) => b.onclick = () => { root.querySelector("#cash-given").value = b.dataset.given; updateChange(); });
    const cashGiven = root.querySelector("#cash-given"); if (cashGiven) cashGiven.oninput = updateChange;
    const cashConfirm = root.querySelector("#cash-confirm"); if (cashConfirm) cashConfirm.onclick = confirmCash;
    const giftOk = root.querySelector("#gift-ok"); if (giftOk) giftOk.onclick = confirmGift;
    const customer = root.querySelector("#customer");
    if (customer) {
      customer.onfocus = () => {};
      customer.oninput = debounce(async () => {
        const rows = await call("retail_store.pos.register.search_customers", { query: customer.value });
        const box = root.querySelector("#cust-results");
        const q = customer.value.trim();
        box.className = "rs-cust-drop";
        box.innerHTML = (rows.length ? rows.map((c) => `<button data-cust="${esc(c.name)}" data-name="${esc(c.customer_name)}"><strong>${esc(c.customer_name)}</strong><small>${esc(c.customer_group || "")}</small><small>${esc(c.name)} | ${esc(c.mobile_no || c.email_id || "")}</small></button>`).join("") : (q ? `<div style="padding:8px">No results for “${esc(q)}”</div>` : ""))
          + (q ? `<button id="new-cust">+ Add “${esc(q)}” as a new customer</button>` : "");
        box.querySelectorAll("[data-cust]").forEach((b) => b.onclick = () => { state.cart.customer = b.dataset.cust; state.cart.customer_name = b.dataset.name; box.innerHTML = ""; price(); });
        const nc = root.querySelector("#new-cust");
        if (nc) nc.onclick = async () => {
          const opts = await call("retail_store.pos.register.customer_form_options", { pos_profile: state.boot.pos_profile });
          state.modal = { type: "customer", tab: "contact", first: q, groups: opts.customer_groups || [] };
          render();
        };
      }, 200);
    }
    bindHistory();
    document.onkeydown = (e) => {
      if (e.target.matches("input,textarea")) return;
      if (e.key === "s" || e.key === "S") { const s = root.querySelector("#search"); if (s) { e.preventDefault(); s.focus(); } }
      if (e.key === "c" || e.key === "C") { const c = root.querySelector("#customer"); if (c) { e.preventDefault(); c.focus(); } }
    };
  }

  function bindHistory() {
    root.querySelectorAll("[data-tab]").forEach((b) => b.onclick = async () => { state.history.tab = b.dataset.tab; if (b.dataset.tab === "continue") await refreshParked(); render(); });
    const hs = root.querySelector("#h-search"); if (hs) hs.onclick = async () => {
      state.history.filters = {
        from_date: val("#h-from"), to_date: val("#h-to"), from_time: val("#h-tfrom"), to_time: val("#h-tto"),
        customer: val("#h-cust"), receipt_or_note: val("#h-note"), pos_profile: val("#h-profile"),
        sold_by: val("#h-sold"), status: val("#h-status"), payment_method: val("#h-pay"), warehouse: val("#h-wh"),
      };
      state.history.start = 0; await loadHistory(); render();
    };
    const hc = root.querySelector("#h-clear"); if (hc) hc.onclick = async () => { state.history.filters = {}; state.history.start = 0; await loadHistory(); render(); };
    const hp = root.querySelector("#h-prev"); if (hp) hp.onclick = async () => { state.history.start = Math.max(0, state.history.start - state.history.limit); await loadHistory(); render(); };
    const hn = root.querySelector("#h-next"); if (hn) hn.onclick = async () => { state.history.start += state.history.limit; await loadHistory(); render(); };
    const he = root.querySelector("#h-export"); if (he) he.onclick = async () => {
      const data = await call("retail_store.pos.register.export_sales_history", { filters: state.history.filters });
      const a = document.createElement("a"); a.href = URL.createObjectURL(new Blob([data.csv], { type: "text/csv" })); a.download = data.filename; a.click();
    };
    root.querySelectorAll("[data-expand]").forEach((b) => b.onclick = () => { state.history.expanded = state.history.expanded === b.dataset.expand ? null : b.dataset.expand; render(); });
    root.querySelectorAll("[data-return]").forEach((b) => b.onclick = async () => {
      const [doctype, name] = b.dataset.return.split(":");
      if (!(await rsConfirm("Process a return for " + name + "?"))) return;
      const ret = await call("retail_store.pos.register.process_return", { doctype, name, pos_profile: state.boot.pos_profile });
      rsAlert("Return draft " + ret.name + " created. Open it in Desk to submit the refund.");
    });
  }

  async function loadHistory() {
    state.history.data = await call("retail_store.pos.register.sales_history", { filters: state.history.filters, start: state.history.start, limit: state.history.limit });
  }

  async function addItem(item) {
    if (!registerIsOpen()) {
      state.page = "open";
      render();
      loadOpenClose();
      return;
    }
    const existing = state.cart.items.find((i) => i.item_code === item.item_code);
    if (existing) existing.qty += 1;
    else state.cart.items.push({ item_code: item.item_code, item_name: item.item_name, qty: 1, rate: item.rate });
    await price();
  }

  async function doPark() {
    const note = (root.querySelector("#park-note") || {}).value || "";
    await call("retail_store.pos.register.park_sale", { cart: { ...cartPayload(), park_note: note } });
    state.cart = emptyCart();
    if (state.boot.taxes_and_charges) state.cart.taxes_and_charges = state.boot.taxes_and_charges;
    state.modal = null; state.priced = null;
    await refreshParked();
    render();
  }
  async function doRetrieve(name) {
    const row = (state.parked || []).find((p) => p.name === name) || {};
    const sale = await call("retail_store.pos.register.retrieve_sale", { name, device_id: deviceId(), doctype: row.doctype });
    state.cart = {
      items: sale.items, customer: sale.customer, customer_name: sale.customer_name, remarks: sale.remarks || "",
      coupon_code: sale.coupon_code || "", additional_discount_percentage: sale.additional_discount_percentage || 0,
      discount_amount: sale.discount_amount || 0, taxes_and_charges: sale.taxes_and_charges, payments: [],
      name: sale.name, park_note: sale.park_note || "",
    };
    state.modal = null; state.page = "sell";
    await refreshParked();
    await price();
  }
  async function discardSale() {
    if (cartEmpty()) return;
    if (!(await rsConfirm("Discard this sale?"))) return;
    if (state.cart.name) await call("retail_store.pos.register.discard_sale", { name: state.cart.name, device_id: deviceId() });
    state.cart = emptyCart();
    if (state.boot.taxes_and_charges) state.cart.taxes_and_charges = state.boot.taxes_and_charges;
    state.modal = null; state.priced = null;
    await refreshParked();
    render();
  }
  async function applyDiscount() {
    const value = Number(root.querySelector("#disc-val").value || 0);
    const limit = state.boot.discount_limit;
    state.cart.pricing_rule = null; state.cart.pricing_rule_title = null; state.cart.coupon_code = "";
    if (state.modal.kind === "%") {
      if (limit != null && value > limit) { root.querySelector("#disc-err").textContent = "Max discount for your role is " + limit + "%. A manager is needed for a larger discount."; return; }
      state.cart.additional_discount_percentage = value; state.cart.discount_amount = 0;
    } else {
      state.cart.discount_amount = value; state.cart.additional_discount_percentage = 0;
    }
    state.modal = null;
    try { await price(); } catch (e) { rsAlert(e.message); }
  }
  async function saveNewCustomer() {
    const payload = {
      first_name: val("#c-first") || (state.modal && state.modal.first) || "",
      last_name: val("#c-last"),
      company_name: val("#c-company"),
      email_id: val("#c-email"),
      mobile_no: val("#c-mobile"),
      customer_group: val("#c-group"),
      street: val("#c-street"),
      city: val("#c-city"),
      state: val("#c-state"),
      pincode: val("#c-pin"),
      country: val("#c-country"),
      note: val("#c-note"),
      pos_profile: state.boot.pos_profile,
    };
    try {
      const created = await call("retail_store.pos.customer.quick_create_customer", payload);
      if (created.existing) { state.cart.customer = created.existing; state.cart.customer_name = created.existing_name; }
      else { state.cart.customer = created.customer; state.cart.customer_name = created.customer_name; }
      state.modal = null; await price();
    } catch (e) { const err = root.querySelector("#cust-err"); if (err) err.textContent = e.message; }
  }
  async function applyPromo() {
    try {
      state.priced = await call("retail_store.pos.register.apply_coupon", { cart: cartPayload(), coupon_code: root.querySelector("#promo-code").value });
      state.cart.coupon_code = root.querySelector("#promo-code").value;
      state.modal = null; render();
    } catch (e) { root.querySelector("#promo-err").textContent = e.message; }
  }

  async function takeMode(btn) {
    const mode = btn.dataset.mode;
    const amount = Number(state.payAmount || (state.priced && (state.priced.remaining || state.priced.grand_total)) || 0);
    if (btn.dataset.cash === "1") {
      const due = await call("retail_store.pos.register.get_cash_due", { grand_total: amount, currency: state.boot.currency });
      state.modal = { type: "cash", mode, due }; render(); return;
    }
    if (btn.dataset.gift === "1") { state.modal = { type: "gift", mode, amount }; render(); return; }
    await submitTender(mode, amount);
  }
  function updateChange() {
    const given = Number(root.querySelector("#cash-given").value || 0);
    const due = state.modal.due.cash_due;
    root.querySelector("#cash-change").textContent = given ? ("Change due " + money(Math.max(0, given - due))) : "";
  }
  async function confirmCash() {
    const given = Number(root.querySelector("#cash-given").value || 0);
    await submitTender(state.modal.mode, given);
  }
  async function confirmGift() {
    const code = root.querySelector("#gift-code").value;
    const card = await call("retail_store.pos.gift_cards.lookup_gift_card", { code, allow_expired: /expired/i.test(state.modal.mode) ? 1 : 0 });
    const amount = Math.min(state.modal.amount, card.balance);
    await submitTender(state.modal.mode, amount, code);
  }
  async function submitTender(mode, amount, gift_card) {
    try {
      const result = await call("retail_store.pos.register.take_payment", { cart: cartPayload(), tender: { mode_of_payment: mode, amount, gift_card } });
      state.cart.payments = result.payments;
      state.cart.name = result.name;
      state.priced = result;
      state.modal = null;
      if (result.settled) {
        const submitted = await call("retail_store.pos.register.submit_sale", { cart: cartPayload() });
        rsAlert("Sale " + submitted.name + " completed.");
        state.cart = emptyCart();
        if (state.boot.taxes_and_charges) state.cart.taxes_and_charges = state.boot.taxes_and_charges;
        state.page = "sell"; state.priced = null;
        await refreshParked();
      }
      render();
    } catch (e) { rsAlert(e.message); }
  }
  async function takeSpecial(kind) {
    if (kind === "account") {
      if (!(await rsConfirm("Put the remaining balance on account?"))) return;
      const submitted = await call("retail_store.pos.register.submit_sale", { cart: cartPayload(), on_account: 1 });
      rsAlert("On-account invoice " + submitted.name);
      state.cart = emptyCart(); state.page = "sell"; render(); return;
    }
    if (kind === "credit") {
      const info = await call("retail_store.store_credit.get_till_credit", { customer: state.cart.customer, pos_profile: state.boot.pos_profile });
      await submitTender(info.mode_of_payment, Math.min(info.balance, state.priced.remaining || state.priced.grand_total));
      return;
    }
    if (kind === "loyalty") {
      state.cart.redeem_loyalty_points = 1;
      await price();
      rsAlert("Loyalty points will be redeemed on this sale when it is paid.");
      return;
    }
    if (kind === "layaway") {
      const depositText = await rsPrompt("Layaway deposit amount", "0"); if (depositText == null) return; const deposit = Number(depositText || 0);
      const mode = (state.boot.modes.find((m) => m.is_cash) || state.boot.modes[0] || {}).mode_of_payment;
      const lay = await call("retail_store.pos.layaway.create_layaway", { pos_profile: state.boot.pos_profile, customer: state.cart.customer, items: state.cart.items, deposit, mode_of_payment: mode });
      rsAlert("Layaway " + lay.name + " created.");
      state.cart = emptyCart(); state.page = "sell"; render();
    }
  }

  async function loadOpenClose() {
    const box = root.querySelector("#open-close");
    if (!box) return;
    if (!state.boot.pos_profile) {
      box.innerHTML = "<p>No POS Profile is assigned to you. Ask a manager to add you to a register.</p>";
      return;
    }
    let ctx;
    try {
      ctx = await call("retail_store.pos.close_preview.get_open_close_context", { pos_profile: state.boot.pos_profile });
    } catch (e) {
      box.innerHTML = "<p>" + esc(e.message || "The register could not be loaded.") + "</p>";
      return;
    }
    if (ctx.mode === "open") {
      box.innerHTML = `<div class="rs-banner">Count the opening float, then open the register.</div>
        ${denomTable(ctx.denominations)}
        <p>Opening float: <strong id="open-total">${money(0)}</strong></p>
        <button class="rs-btn primary" id="do-open">Open register</button>`;
      bindDenom(ctx, "open");
      root.querySelector("#do-open").onclick = async () => {
        const cash = (ctx.modes || []).find((m) => m.is_cash);
        const amounts = {};
        if (cash) amounts[cash.mode_of_payment] = denomTotal(ctx.denominations);
        try {
          await call("retail_store.pos.cash.open_register", { pos_profile: ctx.pos_profile, company: ctx.company, cash_amounts: amounts });
          await boot();
        } catch (e) {
          const err = document.createElement("p");
          err.className = "rs-error";
          err.textContent = e.message || "The register could not be opened.";
          box.prepend(err);
        }
      };
      return;
    }
    state.close.ctx = ctx;
    box.innerHTML = `
      <div class="rs-banner">Close your register to finalize payments and sales for the day.</div>
      <h3>Register details</h3>
      <p>Outlet: ${esc(ctx.outlet)}<br>Register: ${esc(ctx.register)}<br>Closure #: ${esc(ctx.closure_number)}<br>Opening time: ${esc(ctx.opening_time)}</p>
      <h3>Count cash</h3>
      <p>Enter the amount from the till.</p>
      <div class="rs-toggle">
        <button id="cash-total-mode" class="${state.close.cashMode === "total" ? "active" : ""}">Enter cash total only</button>
        <button id="cash-denom-mode" class="${state.close.cashMode === "denom" ? "active" : ""}">Count cash by denomination</button>
      </div>
      ${state.close.cashMode === "denom" ? denomTable(ctx.denominations) : `<p><input id="cash-total-only" type="number" step="0.01" value="${esc(state.close.cashTotal)}"></p>`}
      <p><strong>1 - CASH TOTAL</strong> <span id="cash-run">${money(cashCounted(ctx))}</span></p>
      <h3>Payments summary</h3>
      <p>Balance your register by entering the amount counted from the till and other payment terminals into the empty fields here.</p>
      <p>${esc(ctx.expected_help || "")}</p>
      <table class="rs-table">
        <thead><tr><th>Payment types</th><th>Expected ($)</th><th>Counted ($)</th><th>Differences ($)</th></tr></thead>
        <tbody>
          ${(ctx.modes || []).map((m) => {
            const counted = m.is_cash ? cashCounted(ctx) : (m.system_tracked ? m.expected_amount : (state.close.counted[m.mode_of_payment] ?? ""));
            const diff = m.system_tracked ? "-" : ((Number(counted) || 0) - Number(m.expected_amount)).toFixed(2);
            return `<tr>
              <td>${esc(m.mode_of_payment)}</td>
              <td>${money(m.expected_amount)}</td>
              <td>${m.is_cash || m.system_tracked ? money(counted) : `<input data-count="${esc(m.mode_of_payment)}" value="${esc(counted)}">`}</td>
              <td>${diff}</td>
            </tr>`;
          }).join("")}
          <tr><td>Totals</td><td></td><td>${money(totalCounted(ctx))}</td><td></td></tr>
        </tbody>
      </table>
      <h3>Closing summary</h3>
      <label>Note</label>
      <textarea id="close-note" placeholder="Type to add a register closure note">${esc(state.close.note)}</textarea>
      <p><button class="rs-btn primary" id="do-close">Close register</button></p>`;
    bindDenom(ctx, "close");
    const tmode = root.querySelector("#cash-total-mode"); if (tmode) tmode.onclick = () => { state.close.cashMode = "total"; loadOpenClose(); };
    const dmode = root.querySelector("#cash-denom-mode"); if (dmode) dmode.onclick = () => { state.close.cashMode = "denom"; loadOpenClose(); };
    const totalOnly = root.querySelector("#cash-total-only"); if (totalOnly) totalOnly.oninput = () => { state.close.cashTotal = totalOnly.value; loadOpenClose(); };
    root.querySelectorAll("[data-count]").forEach((inp) => inp.onchange = () => { state.close.counted[inp.dataset.count] = inp.value; loadOpenClose(); });
    const note = root.querySelector("#close-note"); if (note) note.onchange = () => { state.close.note = note.value; };
    root.querySelector("#do-close").onclick = async () => {
      if (ctx.parked_count) {
        if (!(await rsConfirm(ctx.parked_count + " parked sale(s) will be deleted when this shift closes. Continue?"))) return;
      }
      const cash = (ctx.modes || []).find((m) => m.is_cash);
      const cash_amounts = {};
      if (cash) cash_amounts[cash.mode_of_payment] = cashCounted(ctx);
      const other = {};
      (ctx.modes || []).forEach((m) => { if (!m.is_cash) other[m.mode_of_payment] = m.system_tracked ? m.expected_amount : (state.close.counted[m.mode_of_payment] || m.expected_amount); });
      await call("retail_store.pos.cash.close_register", {
        pos_opening_entry: ctx.pos_opening_entry, cash_amounts, other_amounts: other, notes: state.close.note,
      });
      state.boot.shift = null; state.page = "open"; await boot();
    };
  }

  function denomTable(denoms) {
    return `<table class="rs-table"><thead><tr><th>Denomination</th><th>Quantity</th><th>Amount</th></tr></thead><tbody>
      ${(denoms || []).map((d) => `<tr><td>${esc(d.label)}</td><td><input data-denom="${esc(d.key)}" type="number" min="0" value="${esc(state.close.counts[d.key] || 0)}"></td><td>${money((state.close.counts[d.key] || 0) * d.value)}</td></tr>`).join("")}
    </tbody></table>`;
  }
  function bindDenom(ctx, which) {
    root.querySelectorAll("[data-denom]").forEach((inp) => inp.onchange = () => {
      state.close.counts[inp.dataset.denom] = Number(inp.value || 0);
      if (which === "open") {
        const tot = root.querySelector("#open-total"); if (tot) tot.textContent = money(denomTotal(ctx.denominations));
        inp.closest("tr").querySelector("td:last-child").textContent = money((state.close.counts[inp.dataset.denom] || 0) * (ctx.denominations.find((d) => d.key === inp.dataset.denom) || {}).value);
      } else loadOpenClose();
    });
  }
  function denomTotal(denoms) {
    return (denoms || []).reduce((n, d) => n + (Number(state.close.counts[d.key]) || 0) * d.value, 0);
  }
  function cashCounted(ctx) {
    if (state.close.cashMode === "total") return Number(state.close.cashTotal || 0);
    return denomTotal(ctx.denominations);
  }
  function totalCounted(ctx) {
    return (ctx.modes || []).reduce((n, m) => n + (m.is_cash ? cashCounted(ctx) : Number(m.system_tracked ? m.expected_amount : (state.close.counted[m.mode_of_payment] || 0))), 0);
  }

  async function loadCash() {
    const box = root.querySelector("#cash-box");
    
    if (!state.boot.shift) { box.innerHTML = "<p>Open the register first.</p>"; return; }
    const ctx = await call("retail_store.pos.till_cash.get_till_cash_context", { pos_opening_entry: state.boot.shift.name });
    box.innerHTML = `
      <p>Net movement ${money(ctx.net_movement)}</p>
      <select id="cash-dir"><option>In</option><option>Out</option></select>
      <input id="cash-amt" type="number" step="0.01" placeholder="Amount">
      <select id="cash-reason">${(ctx.reasons || []).map((r) => `<option value="${esc(r.name)}">${esc(r.reason_name)}</option>`).join("")}</select>
      <input id="cash-note" placeholder="Note">
      <button class="rs-btn primary" id="cash-save">Record</button>
      <table class="rs-table">${(ctx.movements || []).map((m) => `<tr><td>${esc(m.name)}</td><td>${esc(m.direction)}</td><td>${money(m.amount)}</td><td>${esc(m.reason)}</td></tr>`).join("")}</table>`;
    root.querySelector("#cash-save").onclick = async () => {
      await call("retail_store.pos.till_cash.record_till_cash_movement", {
        pos_opening_entry: state.boot.shift.name, direction: val("#cash-dir"), amount: val("#cash-amt"),
        reason: val("#cash-reason"), note: val("#cash-note"),
      });
      loadCash();
    };
  }

  function val(sel) { const el = root.querySelector(sel); return el ? el.value : ""; }
  function debounce(fn, ms) { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; }

  function formatMoneyInputs() {
    root.querySelectorAll("#pay-amount, #cash-given, #cash-total-only, #cash-amt, #disc-val").forEach((el) => {
      if (el.value !== "" && !Number.isNaN(Number(el.value))) el.value = Number(el.value).toFixed(2);
      el.addEventListener("blur", () => {
        if (el.value !== "" && !Number.isNaN(Number(el.value))) el.value = Number(el.value).toFixed(2);
      });
    });
  }

  boot().catch((e) => { root.innerHTML = "<p style='padding:24px'>" + esc(e.message) + "</p>"; });
})();
