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
    const data = await res.json();
    if (!res.ok || data.exc) throw new Error("Request failed");
    return data.message;
  }
  const esc = (v) => String(v == null ? "" : v).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  function money(v) {
    return (Number(v) || 0).toLocaleString("en-CA", { style: "currency", currency: "CAD" });
  }
  async function tick() {
    try {
      const boot = await call("retail_store.pos.register.get_boot");
      const cart = boot.pos_profile
        ? await call("retail_store.pos.register.get_customer_display", { pos_profile: boot.pos_profile })
        : { items: [] };
      const items = cart.items || [];
      root.innerHTML = `
        <h1>${esc(boot.company_name || "Sale")}</h1>
        <p>${esc(cart.customer_name)}</p>
        <table class="rs-table">
          <thead><tr><th>Qty</th><th>Item</th><th>Amount</th></tr></thead>
          <tbody>
            ${items.map((i) => `<tr><td>${i.qty}</td><td>${esc(i.item_name || i.item_code)}</td><td>${money(i.amount)}</td></tr>`).join("") || "<tr><td colspan=3>Welcome</td></tr>"}
          </tbody>
        </table>
        <h2>Total ${money(cart.grand_total)}</h2>`;
    } catch (e) {
      root.innerHTML = "<p>Waiting for the register…</p>";
    }
  }
  tick();
  setInterval(tick, 1500);
})();
