(function () {
  const root = document.getElementById("rs-customers");
  if (!root) return;
  const csrf = root.dataset.csrf;
  const esc = (v) => String(v == null ? "" : v).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const columns = [
    ["name", "Customer"],
    ["customer_group", "Group"],
    ["email", "Email"],
    ["phone", "Phone"],
    ["location", "City / Province"],
    ["last_purchase", "Last purchase"],
    ["created", "Created"],
  ];
  const filterKeys = ["customer_group", "territory", "province", "has_email", "has_phone", "created_from", "created_to", "last_purchase_from", "last_purchase_to"];
  const keys = ["q", "sort", "dir", "page", "page_size", ...filterKeys];
  const defaults = { sort: "name", dir: "asc", page: "1", page_size: "50" };
  let state = {};
  let options = { customer_group: [], territory: [], province: [] };
  let optionsLoaded = false;
  let timer = null;
  let sequence = 0;
  let controller = null;

  function readURL() {
    const params = new URLSearchParams(location.search);
    state = {};
    keys.forEach((key) => {
      state[key] = params.get(key) || defaults[key] || "";
    });
  }

  function writeURL(push) {
    const params = new URLSearchParams(location.search);
    keys.forEach((key) => {
      const value = state[key] || "";
      if (value && value !== defaults[key]) params.set(key, value);
      else params.delete(key);
    });
    const query = params.toString();
    const url = location.pathname + (query ? "?" + query : "") + location.hash;
    if (url !== location.pathname + location.search + location.hash) {
      history[push ? "pushState" : "replaceState"](null, "", url);
    }
  }

  function select(key, label, all) {
    return '<div><label for="cust-' + key + '">' + esc(label) + '</label>' +
      '<select id="cust-' + key + '" data-filter="' + key + '"><option value="">' + esc(all) + '</option></select></div>';
  }

  function dateRange(key, label, id) {
    return '<div id="' + id + '"><span class="rs-cust-label">' + esc(label) + '</span><div class="rs-cust-range">' +
      '<input type="date" aria-label="' + esc(label) + ' from" title="From" data-filter="' + key + '_from">' +
      '<span aria-hidden="true">–</span>' +
      '<input type="date" aria-label="' + esc(label) + ' to" title="To" data-filter="' + key + '_to"></div></div>';
  }

  root.innerHTML = '<section class="rs-page"><div class="rs-page-head"><div><h1>Customers</h1>' +
    '<p class="rs-page-desc">Search and view your customers.</p></div></div>' +
    '<form id="cust-form" role="search"><div class="rs-search"><input id="cust-q" type="search" aria-label="Search customers" placeholder="Search by name, email or phone" maxlength="140" autocomplete="off"></div>' +
    '<div class="rs-cust-filters">' +
    select("customer_group", "Customer group", "All groups") +
    select("territory", "Territory", "All territories") +
    select("province", "Province / State", "All provinces / states") +
    select("has_email", "Email", "Any") +
    select("has_phone", "Phone", "Any") +
    dateRange("created", "Created", "cust-created") +
    dateRange("last_purchase", "Last purchase", "cust-last-purchase") +
    '<div class="rs-cust-clear"><button type="button" class="btn" id="cust-clear">Clear filters</button></div>' +
    '</div></form>' +
    '<div id="cust-results" aria-live="polite"><p>Loading customers…</p></div></section>';

  const form = root.querySelector("#cust-form");
  const input = root.querySelector("#cust-q");
  const results = root.querySelector("#cust-results");

  function fillSelect(key, label, entries) {
    const el = root.querySelector('[data-filter="' + key + '"]');
    const list = entries.slice();
    const current = state[key] || "";
    if (current && !list.some((e) => e[0] === current)) list.push([current, current]);
    el.innerHTML = '<option value="">' + esc(label) + '</option>' +
      list.map((e) => '<option value="' + esc(e[0]) + '"' + (e[0] === current ? " selected" : "") + '>' + esc(e[1]) + '</option>').join("");
    el.value = current;
  }

  function syncControls(keepSearch) {
    if (!keepSearch) input.value = state.q;
    fillSelect("customer_group", "All groups", options.customer_group.map((v) => [v, v]));
    fillSelect("territory", "All territories", options.territory.map((v) => [v, v]));
    fillSelect("province", "All provinces / states", options.province.map((v) => [v, v]));
    fillSelect("has_email", "Any", [["yes", "Has email"], ["no", "No email"]]);
    fillSelect("has_phone", "Any", [["yes", "Has phone"], ["no", "No phone"]]);
    form.querySelectorAll('input[type="date"]').forEach((el) => { el.value = state[el.dataset.filter] || ""; });
  }

  function pageURL(page) {
    const params = new URLSearchParams(location.search);
    if (page > 1) params.set("page", String(page));
    else params.delete("page");
    const query = params.toString();
    return location.pathname + (query ? "?" + query : "");
  }

  function paint(data) {
    const visible = columns.filter((c) => c[0] !== "last_purchase" || data.show_purchases);
    const p = data.params;
    const head = visible.map(([key, label]) => {
      const active = p.sort === key;
      const next = active && p.dir === "asc" ? "desc" : "asc";
      const arrow = active ? (p.dir === "asc" ? "▲" : "▼") : "↕";
      const aria = active ? (p.dir === "asc" ? "ascending" : "descending") : "none";
      return '<th scope="col" aria-sort="' + aria + '"><button type="button" class="rs-cust-sort" data-sort="' + esc(key) + '" data-dir="' + next + '">' +
        esc(label) + ' <span aria-hidden="true">' + arrow + "</span></button></th>";
    }).join("");

    const body = data.rows.map((r) => {
      const href = String(r.phone_href || "");
      const phone = /^tel:\+[0-9]+(;ext=[0-9]+)?$/.test(href)
        ? '<a href="' + esc(href) + '">' + esc(r.phone_display) + "</a>"
        : esc(r.phone_display);
      const cells = {
        name: esc(r.customer_name || r.name),
        customer_group: esc(r.customer_group),
        email: esc(r.email_id),
        phone: phone,
        location: esc([r.city, r.province].filter(Boolean).join(", ")),
        last_purchase: esc(r.last_purchase),
        created: esc(r.created),
      };
      return "<tr>" + visible.map(([key]) => '<td' + (["phone", "last_purchase", "created"].includes(key) ? ' class="rs-cust-nowrap"' : "") + ">" + cells[key] + "</td>").join("") + "</tr>";
    }).join("");

    const total = Number(data.total) || 0;
    const page = Number(data.page) || 1;
    const pages = Number(data.pages) || 1;
    const size = Number(p.page_size) || 50;
    const first = total ? (page - 1) * size + 1 : 0;
    const last = (page - 1) * size + data.rows.length;
    const link = (target, label, enabled) => enabled
      ? '<a class="btn" data-page="' + target + '" href="' + esc(pageURL(target)) + '">' + label + "</a>"
      : '<button type="button" class="btn" disabled>' + label + "</button>";

    root.querySelector("#cust-last-purchase").hidden = !data.show_purchases;
    results.innerHTML = '<div class="rs-cust-table"><table class="rs-table"><thead><tr>' + head + "</tr></thead><tbody>" +
      (body || '<tr><td colspan="' + visible.length + '">No customers found.</td></tr>') +
      "</tbody></table></div>" +
      '<nav class="rs-cust-pagination" aria-label="Customer pages"><span>' +
      (total ? "Showing " + first.toLocaleString() + "–" + last.toLocaleString() + " of " + total.toLocaleString() : "0") +
      (total === 1 ? " customer" : " customers") + "</span>" +
      '<div class="rs-cust-pages"><label for="cust-size">Rows per page</label><select id="cust-size">' +
      [25, 50, 100].map((n) => '<option value="' + n + '"' + (n === size ? " selected" : "") + ">" + n + "</option>").join("") +
      "</select>" + link(page - 1, "Previous", page > 1) +
      "<span>Page " + page + " of " + pages + "</span>" +
      link(page + 1, "Next", page < pages) + "</div></nav>";
  }

  async function load() {
    const current = ++sequence;
    if (controller) controller.abort();
    controller = new AbortController();
    results.setAttribute("aria-busy", "true");
    const includeOptions = !optionsLoaded;
    try {
      const res = await fetch("/api/method/retail_store.pos.customer_list.get_customer_directory", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-Frappe-CSRF-Token": csrf },
        body: JSON.stringify({ filters: state, include_options: includeOptions ? 1 : 0 }),
        signal: controller.signal,
      });
      const data = await res.json();
      if (!res.ok || data.exc || !data.message) throw new Error("Could not load customers.");
      if (current !== sequence) return;
      const result = data.message;
      if (result.options) {
        options = Object.assign({ customer_group: [], territory: [], province: [] }, result.options);
        optionsLoaded = true;
        syncControls(true);
      }
      state.page = String(result.page);
      writeURL(false);
      paint(result);
    } catch (e) {
      if (current !== sequence || e.name === "AbortError") return;
      results.innerHTML = '<p class="rs-cust-error">' + esc("Could not load customers.") +
        ' <button type="button" class="btn" id="cust-retry">Try again</button></p>';
    } finally {
      if (current === sequence) results.removeAttribute("aria-busy");
    }
  }

  function apply(changes, push) {
    clearTimeout(timer);
    timer = null;
    Object.assign(state, changes);
    if (!Object.prototype.hasOwnProperty.call(changes, "page")) state.page = "1";
    writeURL(Boolean(push));
    load();
  }

  input.addEventListener("input", () => {
    clearTimeout(timer);
    timer = setTimeout(() => {
      apply({ q: input.value }, false);
    }, 300);
  });

  form.addEventListener("submit", (e) => {
    e.preventDefault();
    apply({ q: input.value }, false);
  });

  form.addEventListener("change", (e) => {
    const key = e.target.dataset.filter;
    if (!key) return;
    apply({ [key]: e.target.value, q: input.value }, true);
  });

  root.querySelector("#cust-clear").addEventListener("click", () => {
    const changes = { q: "" };
    filterKeys.forEach((key) => { changes[key] = ""; });
    Object.assign(state, changes);
    syncControls(false);
    apply(changes, true);
  });

  results.addEventListener("click", (e) => {
    const sort = e.target.closest("[data-sort]");
    if (sort) {
      apply({ sort: sort.dataset.sort, dir: sort.dataset.dir, q: input.value }, true);
      return;
    }
    const page = e.target.closest("[data-page]");
    if (page && !e.ctrlKey && !e.metaKey && !e.shiftKey && !e.altKey && e.button === 0) {
      e.preventDefault();
      apply({ page: page.dataset.page, q: input.value }, true);
      return;
    }
    if (e.target.closest("#cust-retry")) load();
  });

  results.addEventListener("change", (e) => {
    if (e.target.id === "cust-size") apply({ page_size: e.target.value, q: input.value }, true);
  });

  window.addEventListener("popstate", () => {
    clearTimeout(timer);
    readURL();
    syncControls(false);
    load();
  });

  readURL();
  syncControls(false);
  load();
})();
