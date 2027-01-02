/* Customer display: mirrors the current cart for the open POS Profile. */
(async function () {
  const root = document.getElementById("rs-display");
  const csrf = root.dataset.csrf;
  async function call(method, args) {
    const res = await fetch("/api/method/" + method, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Frappe-CSRF-Token": csrf },
      body: JSON.stringify(args || {}),
    });
    // Signed out (or the login cookie was replaced by another site on the same address):
    // stop polling so this screen never keeps hitting the server, and send it to the login page.
    if (res.status === 401 || res.status === 403) {
      const err = new Error("Signed out");
      err.signedOut = true;
      throw err;
    }
    const data = await res.json();
    if (!res.ok || data.exc) throw new Error("Request failed");
    return data.message;
  }
  const esc = (v) => String(v == null ? "" : v).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  function money(v) {
    return (Number(v) || 0).toLocaleString("en-CA", { style: "currency", currency: "CAD" });
  }
  const round = (v) => Math.round((Number(v) || 0) * 100) / 100;
  // What a line cost before its discount, or null when it has none.
  function discountOf(i) {
    const list = Number(i.price_list_rate) || 0, rate = Number(i.rate) || 0, qty = Number(i.qty) || 0;
    const each = round(list - rate);
    if (qty <= 0 || each <= 0) return null;
    return { original: round(list * qty), amount: round(each * qty), percent: Number(i.discount_percentage) || 0 };
  }
  function lineHtml(i) {
    const off = discountOf(i);
    const name = off && (i.promotion_title || (off.percent ? round(off.percent) + "% off" : money(off.amount) + " off"));
    return `<tr>
      <td class="rs-display-qty">${esc(i.qty)}</td>
      <td><div class="rs-display-item">
        ${i.image ? `<img class="rs-thumb" src="${esc(i.image)}" alt="">` : '<span class="rs-thumb rs-thumb-empty" aria-hidden="true"></span>'}
        <div><div class="rs-display-name">${esc(i.item_name || i.item_code)}</div>
          <div class="rs-display-sku">${esc(i.item_code)}</div>
          ${off ? `<div class="rs-display-promo">${esc(name)}</div>` : ""}</div>
      </div></td>
      <td>${off ? `<s class="rs-original-price">${money(off.original)}</s><span class="rs-display-price">${money(i.amount)}</span>` : money(i.amount)}</td>
    </tr>`;
  }
  // "GST @ 5.0" reads "GST 5%", as on the register.
  function taxLabel(t) {
    const name = String(t.description || "").trim();
    const rate = Number(t.rate);
    if (!rate) return name || "Tax";
    const plain = name.replace(/\s*(?:@|\(|,|-)?\s*(\d+(?:\.\d+)?)\s*%?\s*\)?$/, (all, n) => (Number(n) === rate ? "" : all));
    return (plain || "Tax") + " " + rate + "%";
  }
  function customerHtml(cart) {
    if (cart.has_customer) {
      const name = cart.customer_first_name;
      return `<p class="rs-display-customer">${name ? "Hi, " + esc(name) + "!" : "You’re on this sale."}</p>`;
    }
    return cart.can_join ? '<p class="rs-display-customer"><button type="button" class="rs-btn primary" id="rs-join-open">Add me to this sale</button></p>' : "";
  }
  function totalsHtml(cart, items) {
    if (!items.length) return "";
    const discount = Number(cart.display_discount_amount != null ? cart.display_discount_amount : cart.discount_amount) || 0;
    const title = cart.discount_title || (cart.coupon_code ? cart.coupon_code + " discount" : "Discount");
    const row = (label, value, cls) => `<div class="rs-total-row${cls || ""}"><span>${esc(label)}</span><span>${value}</span></div>`;
    return '<div class="rs-display-totals">' +
      row("Subtotal", money(items.reduce((sum, i) => sum + (Number(i.amount) || 0), 0))) +
      (discount > 0 ? row(title, "−" + money(discount), " rs-discount-row") : "") +
      (cart.taxes || []).filter((t) => Number(t.tax_amount)).map((t) => row(taxLabel(t), money(t.tax_amount))).join("") +
      "</div>";
  }
  let shown = null;
  // The screen is checked every 1.5 seconds: redraw only when something changed, so pictures don't flicker.
  function show(html) {
    if (html === shown) return;
    shown = html;
    root.innerHTML = html;
  }
  let boot = null;
  let timer = null;
  let chosen = null;
  let current = null;
  const joinHost = document.getElementById("rs-display-join");
  const join = window.rsCustomerJoin && joinHost ? window.rsCustomerJoin(joinHost, { call, esc, joined: () => tick() }) : null;
  root.addEventListener("click", (e) => {
    if (join && current && e.target.closest("#rs-join-open")) join.open(current);
  });
  // The register chosen on this computer's register page.
  function registerChoice() {
    return localStorage.getItem("rs-register-choice") || "{}";
  }
  async function tick() {
    if (document.hidden) return; // nothing to show while the tab is in the background
    try {
      // The register details don't change while the display is open, so fetch them once.
      const choice = registerChoice();
      if (!boot || !boot.pos_profile || choice !== chosen) {
        boot = await call("retail_store.pos.register.get_boot", JSON.parse(choice));
        chosen = choice;
      }
      const cart = boot.pos_profile
        ? await call("retail_store.pos.register.get_customer_display", { pos_profile: boot.pos_profile })
        : { items: [] };
      const items = cart.items || [];
      current = { pos_profile: boot.pos_profile, sale_key: cart.sale_key };
      if (join) join.update(cart.sale_key, cart.can_join);
      show(`
        <h1>${esc(boot.company_name || "Sale")}</h1>
        ${customerHtml(cart)}
        <table class="rs-table">
          <thead><tr><th>Qty</th><th>Item</th><th>Amount</th></tr></thead>
          <tbody>
            ${items.map(lineHtml).join("") || "<tr><td colspan=3>Welcome</td></tr>"}
          </tbody>
        </table>
        ${totalsHtml(cart, items)}
        <h2>Total ${money(cart.grand_total)}</h2>`);
    } catch (e) {
      if (e.signedOut) {
        clearInterval(timer);
        location.href = "/login?redirect-to=" + encodeURIComponent(location.pathname + location.search);
        return;
      }
      show("<p>Waiting for the register…</p>");
    }
  }
  tick();
  timer = setInterval(tick, 1500);
})();
