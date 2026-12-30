(function () {
  const root = document.getElementById("rs-customers");
  if (!root) return;
  const csrf = root.dataset.csrf;
  const esc = (v) => String(v == null ? "" : v).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

  async function load(query) {
    const res = await fetch("/api/method/retail_store.pos.customer.list_customers", {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Frappe-CSRF-Token": csrf },
      body: JSON.stringify({ query: query || "" }),
    });
    const data = await res.json();
    if (!res.ok || data.exc) throw new Error("Could not load customers.");
    return data.message || [];
  }

  function paint(rows, query) {
    root.innerHTML = '<section class="rs-page"><div class="rs-page-head"><div><h1>Customers</h1><p class="rs-page-desc">Search and view your customers.</p></div></div>' +
      '<div class="rs-search"><input id="cust-q" placeholder="Search customers" value="' + esc(query || "") + '"></div>' +
      '<table class="rs-table"><thead><tr><th>Customer</th><th>Group</th><th>Email</th><th>Phone</th></tr></thead><tbody>' +
      rows.map((r) => "<tr><td>" + esc(r.customer_name || r.name) + "</td><td>" + esc(r.customer_group || "") + "</td><td>" + esc(r.email_id || "") + "</td><td>" + esc(r.mobile_no || "") + "</td></tr>").join("") +
      "</tbody></table><p>" + rows.length + " customers</p></section>";
    const input = root.querySelector("#cust-q");
    let timer;
    input.oninput = () => {
      clearTimeout(timer);
      timer = setTimeout(() => refresh(input.value), 250);
    };
  }

  async function refresh(query) {
    try {
      paint(await load(query), query);
      const input = root.querySelector("#cust-q");
      if (input) { input.focus(); input.setSelectionRange(input.value.length, input.value.length); }
    } catch (e) {
      root.innerHTML = "<p style='padding:24px'>" + esc(e.message) + "</p>";
    }
  }
  refresh("");
})();
