/* Receiving suppliers' deliveries at /receiving. The server side is retail_store/receiving.py. */
(function () {
  const root = document.getElementById("rs-receiving");
  if (!root) return;
  const csrf = root.dataset.csrf;
  const API = "retail_store.receiving.";

  const esc = (v) => String(v == null ? "" : v).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const num = (v) => (Number(v) || 0).toLocaleString(undefined, { maximumFractionDigits: 3 });
  const many = (n, one) => num(n) + " " + one + (Number(n) === 1 ? "" : "s");
  const money = (v, currency) => (Number(v) || 0).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 }) + (currency ? " " + currency : "");
  const day = (v) => (v ? new Date(String(v).slice(0, 10) + "T00:00:00").toLocaleDateString(undefined, { dateStyle: "medium" }) : "");
  const $ = (sel) => root.querySelector(sel);
  const newId = () => (window.crypto && crypto.randomUUID ? crypto.randomUUID() : Date.now().toString(36) + "-" + Math.random().toString(36).slice(2) + Math.random().toString(36).slice(2));
  const link = (params) => esc(new URLSearchParams(params).toString());

  let boot = null;
  let view = 0; // changes with every page, so that late answers of the page before are dropped
  let dirty = false;

  async function call(method, args) {
    let res, data;
    try {
      res = await fetch("/api/method/" + API + method, {
        method: "POST",
        headers: { "Content-Type": "application/json", Accept: "application/json", "X-Frappe-CSRF-Token": csrf },
        body: JSON.stringify(args || {}),
      });
      data = await res.json();
    } catch (e) {
      throw new Error("No connection to the server. Nothing is lost: try again.");
    }
    if (res.ok && !data.exc) return data.message;
    let msg = "";
    try { msg = JSON.parse(data._server_messages).map((m) => JSON.parse(m).message).join(" ").replace(/<[^>]*>/g, ""); } catch (e) {}
    throw new Error(msg || (res.status === 403 ? "You can't do this. Your sign-in may have expired: load the page again." : "Something went wrong. Try again."));
  }

  /* ---------- pages ---------- */

  const mayLeave = async () => !dirty || (await window.rsConfirm("This delivery has changes that aren't saved. Leave without saving?"));

  function go(params, replace) {
    dirty = false;
    params = params || { tab: listState.tab };
    history[replace ? "replaceState" : "pushState"](null, "", location.pathname + "?" + new URLSearchParams(params));
    route();
  }
  window.addEventListener("popstate", () => { dirty = false; route(); });
  window.addEventListener("beforeunload", (e) => { if (dirty) { e.preventDefault(); e.returnValue = ""; } });

  // The page changes without loading again, so the menu at the side has to follow.
  function showInMenu(query) {
    document.querySelectorAll('.rs-menu a[href^="/receiving?"]').forEach((a) => {
      const on = a.getAttribute("href") === "/receiving?" + query;
      a.classList.toggle("active", on);
      if (on) { a.setAttribute("aria-current", "page"); a.closest("details").open = true; } else a.removeAttribute("aria-current");
    });
  }

  async function route() {
    const mine = ++view;
    const params = new URLSearchParams(location.search);
    if (TABS.some(([key]) => key === params.get("tab"))) listState.tab = params.get("tab");
    showInMenu(params.get("new") ? "new=1" : "tab=" + listState.tab);
    try {
      boot = boot || (await call("get_boot"));
      if (mine !== view) return;
      if (params.get("delivery")) {
        const data = await call("get_delivery", { name: params.get("delivery") });
        if (mine === view) (data.editable ? editPage : resultPage)(data);
      } else if (params.get("order")) {
        const data = await call("start_order", { order: params.get("order"), store: params.get("store") });
        if (mine === view) editPage(data);
      } else if (params.get("new")) newPage();
      else await listPage(mine);
    } catch (e) {
      if (mine === view) root.innerHTML = '<main class="main"><p class="ic-error" role="alert">' + esc(e.message) + '</p><button class="btn" data-go="">Receive stock</button></main>';
    }
  }

  root.addEventListener("click", async (e) => {
    const target = e.target.closest("[data-go]");
    if (!target) return;
    e.preventDefault();
    if (await mayLeave()) go(target.dataset.go ? Object.fromEntries(new URLSearchParams(target.dataset.go)) : null);
  });

  const fail = (e) => window.rsAlert(e.message);
  // One press, one request.
  const guard = (button, fn) => {
    if (!button) return;
    button.onclick = async () => {
      if (button.disabled) return;
      button.disabled = true;
      try { await fn(); } catch (e) { fail(e); } finally { button.disabled = false; }
    };
  };
  const back = '<button class="ic-back" data-go="">← Receive stock</button>';
  const storeOptions = (chosen, first) => '<option value="">' + first + "</option>" + boot.stores.map((s) => "<option" + (s === chosen ? " selected" : "") + ">" + esc(s) + "</option>").join("");
  const productHtml = (row) => '<div class="ic-product">' + (row.image ? '<img src="' + esc(row.image) + '" alt="" loading="lazy">' : '<span class="ic-noimg"></span>') +
    "<div><strong>" + esc(row.item_name || row.item_code) + "</strong><small>" + esc(row.item_code) + "</small></div></div>";

  /* ---------- the lists ---------- */

  const listState = { tab: "orders", search: "", store: "" };
  const TABS = [["orders", "Expected"], ["draft", "Saved"], ["received", "Received"]];

  async function listPage(mine) {
    root.innerHTML = '<main class="main"><div class="rs-page-head"><div><h1>Receive stock</h1><p class="rs-page-desc">Add a supplier\'s delivery to a store\'s stock.</p></div>' +
      '<button class="btn primary" data-go="new=1">New delivery</button></div><div class="ic-tabs" role="tablist"></div>' +
      '<form class="ic-filters"><div><label for="rc-q">Search</label><input id="rc-q" type="search" placeholder="Supplier or number" value="' + esc(listState.search) + '"></div>' +
      '<div><label for="rc-store">Store</label><select id="rc-store">' + storeOptions(listState.store, "All stores") + '</select></div><button class="btn" type="submit">Search</button></form><div id="rc-list"></div></main>';
    let rows = [], asked = 0;
    async function load(more) {
      const my = ++asked;
      const { tab, search, store } = listState;
      $(".ic-tabs").innerHTML = TABS.map(([key, label]) => '<button type="button" role="tab" data-tab="' + key + '" aria-selected="' + (key === tab) + '" class="' + (key === tab ? "active" : "") + '">' + label + "</button>").join("");
      const args = { search, store, start: more ? rows.length : 0 };
      const data = tab === "orders" ? await call("list_orders", args) : await call("list_deliveries", { ...args, tab });
      if (mine !== view || my !== asked) return;
      rows = more ? rows.concat(data.rows) : data.rows;
      const head = tab === "orders" ? ["Order", "Supplier", "Store", "Expected on", "Still to come", ""] : ["Delivery", "Supplier", "Store", tab === "draft" ? "Saved by" : "Received on", "Products", "Supplier's note"];
      const body = rows.map((r) => {
        const amount = many(r.products, "product") + ", " + many(r.pieces, "piece");
        if (tab === "orders") {
          const to = link({ order: r.name, store: r.store });
          return "<td>" + esc(r.name) + "</td><td>" + esc(r.supplier_name || r.supplier) + "</td><td>" + esc(r.store) + "</td><td>" + esc(day(r.schedule_date)) + "</td><td>" + amount + '</td><td class="n"><button type="button" class="btn" data-go="' + to + '" aria-label="Receive ' + esc(r.name) + '">Receive</button></td>';
        }
        return '<td><a href="?' + link({ delivery: r.name }) + '" data-go="' + link({ delivery: r.name }) + '">' + esc(r.name) + "</a></td><td>" + esc(r.supplier_name) + "</td><td>" + esc(r.store) + "</td><td>" + esc(tab === "draft" ? r.owner : day(r.posting_date)) + "</td><td>" + amount + "</td><td>" + esc(r.supplier_delivery_note) + "</td>";
      });
      const empty = { orders: "No orders are waiting for products. Press New delivery to receive without an order.", draft: "No saved deliveries.", received: "Nothing received yet." }[tab];
      $("#rc-list").innerHTML = rows.length
        ? '<div class="ic-scroll"><table><thead><tr>' + head.map((h) => "<th>" + h + "</th>").join("") + "</tr></thead><tbody><tr>" + body.join("</tr><tr>") + "</tr></tbody></table></div>" + (data.more ? '<button class="btn" id="rc-more">Show more</button>' : "")
        : '<p class="ic-empty">' + empty + "</p>";
      guard($("#rc-more"), () => load(true));
    }
    $(".ic-tabs").onclick = (e) => { const b = e.target.closest("[data-tab]"); if (b) go({ tab: b.dataset.tab }); };
    $(".ic-filters").onsubmit = (e) => { e.preventDefault(); Object.assign(listState, { search: $("#rc-q").value, store: $("#rc-store").value }); load().catch(fail); };
    await load();
  }

  /* ---------- a search box with a list under it ---------- */

  function searchBox(input, search, show, pick) {
    const drop = input.parentNode.querySelector(".ic-drop");
    let typing, asked = 0, rows = [];
    const close = () => { clearTimeout(typing); asked++; drop.hidden = true; };
    const open = (found) => {
      rows = found;
      drop.innerHTML = rows.length ? rows.map((r, i) => '<button type="button" data-pick="' + i + '">' + show(r) + "</button>").join("") : "<p>Nothing found.</p>";
      drop.hidden = false;
    };
    input.oninput = () => {
      close();
      if (!input.value.trim()) return;
      const my = asked;
      typing = setTimeout(async () => {
        try { const found = await search(input.value.trim()); if (my === asked && input.isConnected) open(found); } catch (e) { fail(e); }
      }, 250);
    };
    input.onkeydown = (e) => { if (e.key === "Escape") close(); };
    drop.onclick = (e) => { const b = e.target.closest("[data-pick]"); if (b) { const row = rows[Number(b.dataset.pick)]; close(); pick(row); } };
    return { open, close };
  }

  /* ---------- a new delivery without an order ---------- */

  function newPage() {
    let supplier = null;
    root.innerHTML = '<main class="main">' + back + '<div class="rs-page-head"><div><h1>New delivery</h1><p class="rs-page-desc">If the delivery was ordered, start from the order in the Expected list instead.</p></div></div>' +
      '<section class="ic-card"><div class="ic-grid"><div><label for="rc-store">Store</label><select id="rc-store">' + storeOptions(boot.stores.length === 1 ? boot.stores[0] : "", "Select a store") + "</select></div>" +
      '<div class="ic-search"><label for="rc-supplier">Supplier</label><input id="rc-supplier" autocomplete="off" placeholder="Search suppliers"><div class="ic-drop" hidden></div></div>' +
      '<div><button class="btn primary" id="rc-start">Start</button></div></div>' + (boot.stores.length ? "" : '<p class="ic-error">No store has a warehouse yet. Set up the stores first.</p>') + "</section></main>";
    const input = $("#rc-supplier");
    searchBox(input, (text) => { supplier = null; return call("search_suppliers", { text }); }, (r) => esc(r.supplier_name || r.name), (r) => { supplier = r; input.value = r.supplier_name || r.name; });
    input.addEventListener("input", () => { supplier = null; });
    guard($("#rc-start"), async () => {
      const store = $("#rc-store").value;
      if (!store) throw new Error("Select the store.");
      if (!supplier) throw new Error("Choose the supplier from the list.");
      editPage({ store, supplier: supplier.name, supplier_name: supplier.supplier_name, order: null, lines: [], drafts: [], left_out: 0 });
    });
  }

  /* ---------- scanning a delivery ---------- */

  function beep() {
    try {
      const audio = (beep.audio = beep.audio || new (window.AudioContext || window.webkitAudioContext)());
      const tone = audio.createOscillator();
      const volume = audio.createGain();
      tone.frequency.value = 220;
      volume.gain.value = 0.15;
      tone.connect(volume).connect(audio.destination);
      tone.start();
      tone.stop(audio.currentTime + 0.35);
    } catch (e) {}
  }

  function headHtml(d, title, actions) {
    return back + '<div class="rs-page-head"><div><h1>' + esc(title) + '</h1><p class="rs-page-desc">' + esc([d.store, d.order ? "Order " + d.order : "Without an order", d.saved_by ? "Saved by " + d.saved_by : ""].filter(Boolean).join(" · ")) + '</p></div><div class="ic-actions">' + actions + "</div></div>";
  }

  function editPage(d) {
    const costs = boot.can_manage;
    const receivingId = newId();
    let lines = d.lines;
    let currency = d.currency || "";
    root.innerHTML = '<main class="main">' + headHtml(d, d.supplier_name || d.supplier, '<button class="btn" id="rc-save">Save for later</button>' + (costs ? '<button class="btn primary" id="rc-complete">Complete</button>' : "")) +
      (d.drafts.length ? '<p class="ic-note">A delivery of this order is already saved: ' + d.drafts.map((n) => '<a href="?' + link({ delivery: n }) + '" data-go="' + link({ delivery: n }) + '">' + esc(n) + "</a>").join(", ") + ".</p>" : "") +
      (d.left_out ? '<p class="ic-note">' + many(d.left_out, "product") + " of this order can't be received here, such as services or products with batch or serial numbers. Receive those in the Desk.</p>" : "") +
      '<section class="ic-card"><form class="ic-scan"><div class="ic-search"><label for="rc-code">Scan or search products of ' + esc(d.supplier_name || d.supplier) + '</label><input id="rc-code" autocomplete="off" autocapitalize="off" spellcheck="false" placeholder="Barcode, SKU, supplier\'s number or name"><div class="ic-drop" hidden></div></div>' +
      '<div><label for="rc-qty">Quantity</label><input id="rc-qty" inputmode="decimal" value="1"></div><button class="btn primary" type="submit">Add</button></form>' +
      '<div class="ic-grid"><div><label for="rc-note">Supplier\'s packing slip or invoice number</label><input id="rc-note" maxlength="140" value="' + esc(d.note) + '"></div></div></section>' +
      '<div id="rc-problems" role="alert"></div><div id="rc-lines"></div><div class="rc-foot">' + (d.order ? '<button class="btn" id="rc-all">Everything arrived</button>' : "") + (d.can_discard ? '<button class="btn ic-danger" id="rc-discard">Discard delivery</button>' : "") + "</div>" +
      (costs ? "" : '<p class="ic-empty">Save the delivery when you are done. A manager checks it and adds it to the stock.</p>') + "</main>";
    const code = $("#rc-code");
    const qty = $("#rc-qty");

    function problem(text) {
      beep();
      const p = document.createElement("p");
      p.className = "ic-error";
      p.textContent = text + " ";
      const close = document.createElement("button");
      close.type = "button";
      close.className = "ic-link";
      close.textContent = "Close";
      close.onclick = () => p.remove();
      p.appendChild(close);
      if ($("#rc-problems")) $("#rc-problems").appendChild(p);
    }

    function differenceHtml(r) {
      const diff = Math.round((r.qty - r.ordered) * 1e6) / 1e6;
      if (!d.order || !diff) return "";
      if (!r.ordered) return "<em>Not ordered</em>";
      return '<em class="' + (diff < 0 ? "minus" : "plus") + '">' + (diff < 0 ? num(-diff) + " missing" : num(diff) + " more than ordered") + "</em>";
    }
    function paint(flash) {
      const pieces = lines.reduce((sum, r) => sum + (r.qty || 0), 0);
      const total = lines.reduce((sum, r) => sum + (r.qty || 0) * (r.rate || 0), 0);
      $("#rc-lines").innerHTML = lines.length
        ? '<div class="ic-scroll"><table><thead><tr><th>Product</th>' + (d.order ? '<th class="n">Expected</th>' : "") + '<th class="n">Received</th>' + (costs ? '<th class="n">Cost each' + (currency ? " (" + esc(currency) + ")" : "") + '</th><th class="n">Total</th>' : "") + "<th></th></tr></thead><tbody>" +
          lines.map((r, i) => '<tr data-i="' + i + '"' + (r.item_code === flash ? ' class="ic-flash"' : "") + "><td>" + productHtml(r) + "</td>" + (d.order ? '<td class="n">' + num(r.ordered) + "</td>" : "") +
            '<td class="n"><input class="ic-counted" data-field="qty" inputmode="decimal" aria-label="Received ' + esc(r.item_name) + '" value="' + esc(r.qty) + '">' + differenceHtml(r) + "</td>" +
            (costs ? '<td class="n"><input class="rc-rate" data-field="rate" inputmode="decimal" placeholder="Cost" aria-label="Cost of ' + esc(r.item_name) + '" value="' + esc(r.rate) + '"></td><td class="n">' + money((r.qty || 0) * (r.rate || 0)) + "</td>" : "") +
            '<td class="n">' + (r.ordered ? "" : '<button type="button" class="ic-link" data-remove aria-label="Remove ' + esc(r.item_name) + '">Remove</button>') + "</td></tr>").join("") +
          "</tbody><tfoot><tr><td>" + many(lines.filter((r) => r.qty).length, "product") + "</td>" + (d.order ? "<td></td>" : "") + '<td class="n">' + num(pieces) + "</td>" + (costs ? '<td></td><td class="n">' + money(total, currency) + "</td>" : "") + "<td></td></tr></tfoot></table></div>"
        : '<p class="ic-empty">No products yet. Scan the first one.</p>';
    }

    // A product without a supplier: a manager can link it to this one.
    async function linkSupplier(rows) {
      const names = rows.slice(0, 5).map((r) => r.item_name).join(", ") + (rows.length > 5 ? " and " + (rows.length - 5) + " more" : "");
      if (!(await window.rsConfirm(names + (rows.length === 1 ? " has" : " have") + " no supplier yet. Make " + (d.supplier_name || d.supplier) + " the supplier?"))) return false;
      await call("link_products", { supplier: d.supplier, item_codes: rows.map((r) => r.item_code) });
      return true;
    }

    async function add(row, pieces) {
      if (row.unlinked) {
        if (!(await linkSupplier([row]))) return;
        row.unlinked = 0;
      }
      let line = lines.find((r) => r.item_code === row.item_code);
      if (!line) lines.unshift((line = { ...row, ordered: 0, qty: 0 }));
      line.qty = Math.round((line.qty + pieces) * 1e6) / 1e6;
      if (row.currency) currency = row.currency;
      dirty = true;
      paint(line.item_code);
    }
    const readQty = () => {
      const n = Number(qty.value.trim().replace(",", "."));
      if (!(n > 0) || n > 100000) throw new Error("Enter the quantity as a number above 0.");
      return n;
    };
    const find = (text) => call("find_products", { text, store: d.store, supplier: d.supplier, order: d.order });
    const box = searchBox(code, async (text) => (await find(text)).rows, (r) => esc(r.item_name) + " <small>" + esc(r.item_code) + (r.unlinked ? " · No supplier yet" : "") + "</small>", async (r) => {
      try { const n = readQty(); code.value = ""; qty.value = "1"; await add(r, n); } catch (e) { problem(e.message); }
      if (code.isConnected) code.focus();
    });
    // Scans are looked up one after the other, so a fast scanner never loses one.
    let last = Promise.resolve();
    $(".ic-scan").onsubmit = (e) => {
      e.preventDefault();
      const text = code.value.trim();
      box.close();
      if (!text) return;
      let n;
      try { n = readQty(); } catch (err) { return problem(err.message); }
      code.value = "";
      qty.value = "1";
      code.focus();
      last = last.then(async () => {
        try {
          const found = await find(text);
          if (!code.isConnected) return;
          if (found.exact) await add(found.rows[0], n * found.pieces);
          else if (found.rows.length && !code.value) { code.value = text; qty.value = String(n); box.open(found.rows); }
          else problem(text + " was not found. Only products of " + (d.supplier_name || d.supplier) + " can be received here.");
        } catch (err) { if (code.isConnected) problem(text + ": " + err.message); }
      });
    };

    $("#rc-lines").addEventListener("change", (e) => {
      const field = e.target.dataset.field;
      if (!field) return;
      const line = lines[Number(e.target.closest("tr").dataset.i)];
      const text = e.target.value.trim().replace(",", ".");
      const n = text === "" ? (field === "qty" ? 0 : null) : Number(text);
      if (n !== null && !(n >= 0)) problem("Enter a number that isn't below zero.");
      else { line[field] = n; dirty = true; }
      // After the click or Tab that left the field, so that it still finds its target.
      const next = () => { const a = document.activeElement; return a && a.dataset.field && root.contains(a) ? [a.closest("tr").dataset.i, a.dataset.field] : null; };
      setTimeout(() => {
        const at = next();
        paint();
        if (at) { const el = $('tr[data-i="' + at[0] + '"] [data-field="' + at[1] + '"]'); if (el) { el.focus(); el.select(); } }
      }, 150);
    });
    $("#rc-lines").addEventListener("click", (e) => {
      if (!e.target.closest("[data-remove]")) return;
      lines.splice(Number(e.target.closest("tr").dataset.i), 1);
      dirty = true;
      paint();
    });
    $("#rc-note").oninput = () => { dirty = true; };
    guard($("#rc-all"), async () => { lines.forEach((r) => { if (r.ordered > r.qty) r.qty = r.ordered; }); dirty = true; paint(); });

    async function save(complete, sameNote) {
      await last;
      const data = await call("save_delivery", {
        store: d.store, supplier: d.supplier, order: d.order, name: d.name, modified: d.modified, receiving_id: receivingId, note: $("#rc-note").value,
        lines: lines.filter((r) => r.qty).map((r) => ({ item_code: r.item_code, qty: r.qty, rate: r.rate })), complete: complete ? 1 : 0, same_note: sameNote ? 1 : 0,
      });
      if (data.unlinked) return (await linkSupplier(data.unlinked)) ? save(complete, sameNote) : undefined;
      if (data.same_note) {
        if (await window.rsConfirm("Number " + $("#rc-note").value.trim() + " of this supplier was already received on " + day(data.same_note.posting_date) + " (" + data.same_note.name + "). Receive it again?")) return save(complete, true);
        return;
      }
      dirty = false;
      if (complete) return go({ delivery: data.name }, true);
      go(null, true);
      window.rsAlert("Saved. It is in the Saved list.");
    }
    guard($("#rc-save"), () => { listState.tab = "draft"; return save(false); });
    guard($("#rc-complete"), async () => {
      await last;
      const got = lines.filter((r) => r.qty);
      if (!got.length) throw new Error("Scan at least one product first.");
      const missing = d.order ? lines.filter((r) => r.qty < r.ordered).length : 0;
      if (await window.rsConfirm("Add " + many(got.reduce((s, r) => s + r.qty, 0), "piece") + " of " + many(got.length, "product") + " to the stock of " + d.store + "?" + (missing ? " " + many(missing, "product") + " did not arrive in full. The order keeps waiting for the rest." : ""))) await save(true);
    });
    guard($("#rc-discard"), async () => {
      if (!(await window.rsConfirm("Discard this delivery? No stock changes."))) return;
      await call("discard_delivery", { name: d.name });
      go(null, true);
    });
    paint();
    code.focus();
  }

  /* ---------- a completed delivery ---------- */

  function resultPage(d) {
    const costs = boot.can_manage;
    const total = d.lines.reduce((sum, r) => sum + r.qty * (r.rate || 0), 0);
    const codes = d.lines.map((r) => r.item_code).filter((c) => !c.includes(",")).slice(0, 100);
    root.innerHTML = '<main class="main">' + headHtml(d, d.supplier_name || d.supplier, '<span class="ic-status">' + (["Draft", "Received " + day(d.posting_date), "Cancelled"][d.docstatus]) + "</span>") +
      '<p class="ic-empty">' + esc([d.name, d.note ? "Supplier's number " + d.note : ""].filter(Boolean).join(" · ")) + "</p>" +
      '<div class="ic-scroll"><table><thead><tr><th>Product</th><th class="n">Received</th>' + (costs ? '<th class="n">Cost each (' + esc(d.currency) + ')</th><th class="n">Total</th>' : "") + "</tr></thead><tbody>" +
      d.lines.map((r) => "<tr><td>" + productHtml(r) + '</td><td class="n">' + num(r.qty) + "</td>" + (costs ? '<td class="n">' + money(r.rate) + '</td><td class="n">' + money(r.qty * (r.rate || 0)) + "</td>" : "") + "</tr>").join("") +
      "</tbody><tfoot><tr><td>" + many(d.lines.length, "product") + '</td><td class="n">' + num(d.lines.reduce((s, r) => s + r.qty, 0)) + "</td>" + (costs ? '<td></td><td class="n">' + money(total, d.currency) + "</td>" : "") + "</tr></tfoot></table></div>" +
      '<div class="rc-foot"><button class="btn primary" data-go="">Done</button>' + (boot.labels && d.docstatus === 1 && codes.length ? '<a class="btn" href="/label-creator?items=' + encodeURIComponent(codes.join(",")) + '">Print labels</a>' : "") +
      (d.show_desk ? '<a class="btn" href="/desk/purchase-receipt/' + encodeURIComponent(d.name) + '">Open in the Desk</a>' : "") + (d.can_cancel ? '<button class="btn ic-danger" id="rc-cancel">Cancel delivery</button>' : "") + "</div></main>";
    guard($("#rc-cancel"), async () => {
      if (!(await window.rsConfirm("Cancel this delivery? Its products are taken out of the stock of " + d.store + " again."))) return;
      resultPage(await call("cancel_delivery", { name: d.name }));
    });
  }

  route();
})();
