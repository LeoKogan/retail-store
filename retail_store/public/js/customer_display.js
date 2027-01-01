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
  let boot = null;
  let timer = null;
  let chosen = null;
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
      if (e.signedOut) {
        clearInterval(timer);
        location.href = "/login?redirect-to=" + encodeURIComponent(location.pathname + location.search);
        return;
      }
      root.innerHTML = "<p>Waiting for the register…</p>";
    }
  }
  tick();
  timer = setInterval(tick, 1500);
})();
