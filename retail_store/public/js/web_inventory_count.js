/* Inventory counts at /inventory-count. The server side is retail_store/inventory_count.py. */
(function () {
  const root = document.getElementById("rs-count");
  if (!root) return;
  const csrf = root.dataset.csrf;
  const API = "retail_store.inventory_count.";
  const REFRESH = 5000;

  const esc = (v) => String(v == null ? "" : v).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const num = (v) => (v == null ? "–" : (Number(v) || 0).toLocaleString(undefined, { maximumFractionDigits: 3 }));
  const signed = (v) => (Number(v) > 0 ? "+" : "") + num(v);
  const many = (n, one) => num(n) + " " + one + (Number(n) === 1 ? "" : "s");
  const $ = (sel) => root.querySelector(sel);
  const newId = () => (window.crypto && crypto.randomUUID ? crypto.randomUUID() : Date.now().toString(36) + "-" + Math.random().toString(36).slice(2) + Math.random().toString(36).slice(2));
  // Server times are in the site's time zone: show them as they are.
  const when = (v) => {
    if (!v) return "";
    const d = new Date(String(v).slice(0, 19).replace(" ", "T"));
    return isNaN(d) ? "" : d.toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
  };

  let boot = null;
  let view = 0; // changes with every page, so that late answers of the page before are dropped
  let timer = null;

  class Offline extends Error {}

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
      throw new Offline("No connection to the server.");
    }
    if (res.ok && !data.exc) return data.message;
    // Two requests got in each other's way, or the server is restarting: the same request can be sent again.
    if ([502, 503, 504].includes(res.status) || ["QueryDeadlockError", "QueryTimeoutError"].includes(data.exc_type)) throw new Offline("The server is busy.");
    let msg = "";
    try { msg = JSON.parse(data._server_messages).map((m) => JSON.parse(m).message).join(" ").replace(/<[^>]*>/g, ""); } catch (e) {}
    throw new Error(msg || (res.status === 403 ? "You can't do this. Your sign-in may have expired: load the page again." : "Something went wrong. Try again."));
  }

  /* ---------- pages ---------- */

  function go(params, replace) {
    const url = location.pathname + (params ? "?" + new URLSearchParams(params) : "");
    history[replace ? "replaceState" : "pushState"](null, "", url);
    route();
  }
  window.addEventListener("popstate", route);

  async function route() {
    clearInterval(timer);
    const mine = ++view;
    const params = new URLSearchParams(location.search);
    try {
      boot = boot || (await call("get_boot"));
      if (mine !== view) return;
      if (params.get("count")) await countPage(params.get("count"), params.get("review") === "1", mine);
      else if (params.get("new") && boot.can_manage) newPage();
      else await listPage(mine);
    } catch (e) {
      if (mine === view) root.innerHTML = '<main class="main"><p class="ic-error" role="alert">' + esc(e.message) + '</p><button class="btn" data-go="">Inventory counts</button></main>';
    }
  }

  root.addEventListener("click", (e) => {
    const link = e.target.closest("[data-go]");
    if (!link) return;
    e.preventDefault();
    go(link.dataset.go ? Object.fromEntries(new URLSearchParams(link.dataset.go)) : null);
  });

  const fail = (e) => window.rsAlert(e.message);
  // One press, one request.
  const guard = (button, fn) => {
    button.onclick = async () => {
      if (button.disabled) return;
      button.disabled = true;
      try { await fn(); } catch (e) { fail(e); } finally { button.disabled = false; }
    };
  };
  const tabsHtml = (tabs, active) => '<div class="ic-tabs" role="tablist">' + tabs.map(([key, label, n]) =>
    '<button type="button" role="tab" data-tab="' + key + '" aria-selected="' + (key === active) + '" class="' + (key === active ? "active" : "") + '">' + esc(label) + (n == null ? "" : ' <span data-n="' + key + '">(' + num(n) + ")</span>") + "</button>").join("") + "</div>";
  const productHtml = (row, extra) => '<div class="ic-product">' + (row.image ? '<img src="' + esc(row.image) + '" alt="" loading="lazy">' : '<span class="ic-noimg"></span>') +
    "<div><strong>" + esc(row.item_name || row.item_code) + "</strong><small>" + esc(row.item_code) + (row.inactive ? " · Inactive" : "") + (extra || "") + "</small></div></div>";

  /* ---------- the list ---------- */

  const listState = { tab: "due", search: "", store: "", from_date: "", to_date: "" };

  async function listPage(mine) {
    root.innerHTML = '<main class="main"><div class="rs-page-head"><div><h1>Inventory counts</h1><p class="rs-page-desc">Count a store\'s stock and correct what is different.</p></div>' +
      (boot.can_manage ? '<button class="btn primary" data-go="new=1">Add inventory count</button>' : "") + '</div><div id="ic-tabs"></div>' +
      '<form class="ic-filters"><div><label for="ic-q">Search counts</label><input id="ic-q" type="search" placeholder="Count name" value="' + esc(listState.search) + '"></div>' +
      '<div><label for="ic-store">Store</label><select id="ic-store"><option value="">All stores</option>' + boot.stores.map((s) => '<option' + (s === listState.store ? " selected" : "") + ">" + esc(s) + "</option>").join("") + "</select></div>" +
      '<div><label for="ic-from">From</label><input id="ic-from" type="date" value="' + esc(listState.from_date) + '"></div><div><label for="ic-to">To</label><input id="ic-to" type="date" value="' + esc(listState.to_date) + '"></div>' +
      '<button class="btn" type="submit">Search</button></form><div id="ic-list"></div></main>';
    $(".ic-filters").onsubmit = (e) => {
      e.preventDefault();
      Object.assign(listState, { search: $("#ic-q").value, store: $("#ic-store").value, from_date: $("#ic-from").value, to_date: $("#ic-to").value });
      load().catch(fail);
    };
    let rows = [];
    async function load(more) {
      const data = await call("list_counts", { ...listState, start: more ? rows.length : 0 });
      if (mine !== view) return;
      rows = more ? rows.concat(data.rows) : data.rows;
      $("#ic-tabs").innerHTML = tabsHtml([["due", "Due", data.totals.due], ["upcoming", "Upcoming", data.totals.upcoming], ["completed", "Completed"], ["cancelled", "Cancelled"]], listState.tab);
      $("#ic-tabs").onclick = (e) => {
        const tab = e.target.closest("[data-tab]");
        if (tab) { listState.tab = tab.dataset.tab; load().catch(fail); }
      };
      $("#ic-list").innerHTML = rows.length
        ? '<div class="ic-scroll"><table><thead><tr><th>Name</th><th>Store</th><th>Start</th><th>Status</th><th>Count</th></tr></thead><tbody>' +
          rows.map((r) => '<tr><td><a href="?count=' + encodeURIComponent(r.name) + '" data-go="count=' + encodeURIComponent(r.name) + '">' + esc(r.title) + "</a></td><td>" + esc(r.store) + "</td><td>" + esc(when(r.start_at)) + "</td><td>" + esc(r.status) + "</td><td>" + esc(r.count_type) + "</td></tr>").join("") +
          "</tbody></table></div>" + (data.more ? '<button class="btn" id="ic-more">Show more</button>' : "")
        : '<p class="ic-empty">No counts here.</p>';
      if ($("#ic-more")) guard($("#ic-more"), () => load(true));
    }
    await load();
  }

  /* ---------- a new count ---------- */

  function newPage() {
    const chosen = []; // {kind, value, label}
    let type = "Partial";
    const KINDS = { suppliers: "Supplier", brands: "Brand", item_groups: "Item group", items: "Product" };
    root.innerHTML = '<main class="main"><button class="ic-back" data-go="">← Inventory counts</button><div class="rs-page-head"><div><h1>Add inventory count</h1><p class="rs-page-desc">Start a count now, or plan it for later.</p></div>' +
      '<div class="ic-actions"><button class="btn" id="ic-save">Save and exit</button><button class="btn primary" id="ic-start">Start count</button></div></div>' +
      '<section class="ic-card"><h2>General</h2><div class="ic-grid"><div><label for="ic-date">Start date and time</label><input id="ic-date" type="datetime-local" value="' + esc(boot.now) + '"></div>' +
      '<div><label for="ic-store">Store</label><select id="ic-store"><option value="">Select a store</option>' + boot.stores.map((s) => "<option>" + esc(s) + "</option>").join("") + "</select></div>" +
      '<div><label for="ic-name">Count name</label><input id="ic-name" maxlength="140" placeholder="Store and start time, if left empty"></div></div>' +
      (boot.stores.length ? "" : '<p class="ic-error">No store has a warehouse yet. Set up the stores first.</p>') +
      '<label class="ic-check"><input type="checkbox" id="ic-hide"> Hide the expected quantities from staff while they count</label></section>' +
      '<section class="ic-card"><h2>Products to count</h2><div class="ic-types" role="radiogroup" aria-label="Partial or full">' +
      '<button type="button" role="radio" data-type="Partial"><strong>Partial count</strong><span>Choose the products to count.</span></button>' +
      '<button type="button" role="radio" data-type="Full"><strong>Full count</strong><span>Every product that keeps stock, also those with no stock in this store.</span></button></div>' +
      '<label class="ic-check"><input type="checkbox" id="ic-inactive"> Include inactive products. They aren\'t for sale but may still be in stock.</label>' +
      '<div id="ic-pick"><label for="ic-add">Add suppliers, brands, item groups or products. You can paste up to 250 SKUs.</label><div class="ic-search"><input id="ic-add" autocomplete="off" placeholder="Search, or paste SKUs"><div class="ic-drop" hidden></div></div><div class="ic-chips"></div></div>' +
      '<p id="ic-preview" class="ic-preview" aria-live="polite"></p></section></main>';

    const args = () => {
      const selection = {};
      chosen.forEach((c) => (selection[c.kind] = selection[c.kind] || []).push(c.value));
      return { store: $("#ic-store").value, count_type: type, include_inactive: $("#ic-inactive").checked ? 1 : 0, selection };
    };
    let asked = 0;
    async function preview() {
      const mine = ++asked;
      const a = args();
      const box = $("#ic-preview");
      if (!a.store || (type === "Partial" && !chosen.length)) { box.textContent = a.store ? "0 products will be counted." : "Select a store to see how many products will be counted."; return; }
      try {
        const n = await call("preview_count", a);
        if (mine !== asked || !box.isConnected) return;
        box.textContent = num(n.products) + (n.products === 1 ? " product" : " products") + " will be counted." +
          (n.tracked ? " " + num(n.tracked) + " with batch or serial numbers are left out: count those in the Desk." : "");
      } catch (e) { if (mine === asked) box.textContent = e.message; }
    }
    function paint() {
      root.querySelectorAll("[data-type]").forEach((b) => { b.classList.toggle("active", b.dataset.type === type); b.setAttribute("aria-checked", b.dataset.type === type); });
      $("#ic-pick").hidden = type === "Full";
      $(".ic-chips").innerHTML = chosen.map((c, i) => "<span>" + esc(KINDS[c.kind] + ": " + c.label) + ' <button type="button" data-drop="' + i + '" aria-label="Remove ' + esc(c.label) + '">×</button></span>').join("");
      preview();
    }
    const add = (rows) => {
      rows.forEach((r) => { if (!chosen.some((c) => c.kind === r.kind && c.value === r.value)) chosen.push(r); });
      paint();
    };
    root.querySelectorAll("[data-type]").forEach((b) => (b.onclick = () => { type = b.dataset.type; paint(); }));
    $(".ic-chips").onclick = (e) => { const b = e.target.closest("[data-drop]"); if (b) { chosen.splice(Number(b.dataset.drop), 1); paint(); } };
    $("#ic-store").onchange = $("#ic-inactive").onchange = preview;

    const input = $("#ic-add");
    const drop = $(".ic-drop");
    let typing, found = [], searched = 0;
    const search = async () => {
      const text = input.value.trim();
      const mine = ++searched;
      if (!text) { drop.hidden = true; return; }
      try { found = await call("search_selection", { text }); } catch (e) { return fail(e); }
      if (mine !== searched || !drop.isConnected) return;
      drop.innerHTML = found.length ? found.map((r, i) => '<button type="button" data-pick="' + i + '"><small>' + KINDS[r.kind] + "</small> " + esc(r.label) + (r.sku ? " <small>" + esc(r.sku) + "</small>" : "") + "</button>").join("") : "<p>Nothing found.</p>";
      drop.hidden = false;
    };
    input.oninput = () => { clearTimeout(typing); typing = setTimeout(search, 250); };
    input.onkeydown = (e) => { if (e.key === "Escape") drop.hidden = true; };
    drop.onclick = (e) => { const b = e.target.closest("[data-pick]"); if (b) { add([found[Number(b.dataset.pick)]]); input.value = ""; drop.hidden = true; input.focus(); } };
    input.onpaste = async (e) => {
      const text = (e.clipboardData || window.clipboardData).getData("text");
      if (!/[\n\t,]/.test(text.trim())) return;
      e.preventDefault();
      try {
        const got = await call("read_skus", { text });
        add(got.found);
        if (got.unknown.length) window.rsAlert(got.unknown.length + " not found or can't be counted: " + got.unknown.slice(0, 10).join(", "));
      } catch (err) { fail(err); }
    };

    const save = async (start) => {
      const name = await call("create_count", { ...args(), title: $("#ic-name").value, start_at: $("#ic-date").value.replace("T", " "), hide_expected: $("#ic-hide").checked ? 1 : 0, start });
      if (start) go({ count: name }, true); else go(null, true);
    };
    guard($("#ic-save"), () => save(0));
    guard($("#ic-start"), () => save(1));
    paint();
  }

  /* ---------- counting ---------- */

  // Scans wait here and go to the server one by one. Each has its own id, so sending one again never counts it twice.
  const queue = [];
  let sending = false;
  window.addEventListener("beforeunload", (e) => { if (queue.length) { e.preventDefault(); e.returnValue = ""; } });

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

  const isQuick = () => { try { return localStorage.getItem("retail_count_quick") !== "0"; } catch (e) { return true; } };

  async function countPage(name, review, mine) {
    let count = await call("get_count", { name });
    if (mine !== view) return;
    if (count.status === "Scheduled") return plannedPage(count);
    if (count.status !== "Counting" || (review && count.can_manage)) return reviewPage(count, mine);
    // showInactive only filters this list. Every time the count is opened it starts unchecked.
    const state = { tab: count.products ? "all" : "counted", search: "", rows: [], more: false, picked: null, showInactive: false };

    root.innerHTML = '<main class="main"><button class="ic-back" data-go="">← Inventory counts</button><div class="rs-page-head"><div><h1>' + esc(count.title) + "</h1>" + detailsHtml(count) + "</div>" +
      '<div class="ic-actions"><span id="ic-saved" aria-live="polite"></span><button class="btn" data-go="">Pause</button>' + (count.can_manage ? '<button class="btn primary" data-go="count=' + encodeURIComponent(name) + '&review=1">Review</button>' : "") + "</div></div>" +
      (count.error ? '<p class="ic-error" role="alert">The stock was not fully updated: ' + esc(count.error) + "</p>" : "") +
      '<div class="ic-count"><div class="ic-left"><form class="ic-scan"><div class="ic-search"><label for="ic-code">Scan or search products</label><input id="ic-code" autocomplete="off" autocapitalize="off" spellcheck="false" placeholder="Barcode, SKU or name"><div class="ic-drop" hidden></div></div>' +
      '<div class="ic-qty"><label for="ic-qty">Quantity</label><input id="ic-qty" inputmode="decimal" value="1"></div><button class="btn primary" type="submit">Count</button>' +
      '<label class="ic-check"><input type="checkbox" id="ic-quick"' + (isQuick() ? " checked" : "") + '> Quick scan: count as soon as it is scanned</label></form>' +
      '<div id="ic-problems" role="alert"></div><div id="ic-tabs"></div><label class="ic-check"><input type="checkbox" id="ic-show-inactive"' + (state.showInactive ? " checked" : "") + '> Show inactive products</label><p class="ic-empty" id="ic-hidden-inactive"></p><div class="ic-listsearch"><input id="ic-filter" type="search" placeholder="Find in this list" aria-label="Find in this list"></div><div id="ic-list"></div></div>' +
      '<aside class="ic-card ic-last"><h2>Your last counted items</h2><div id="ic-mine"></div></aside></div></main>';

    const code = $("#ic-code");
    const qty = $("#ic-qty");
    const drop = $(".ic-search .ic-drop");
    const quick = $("#ic-quick");
    const alive = () => mine === view;

    /* what the page shows */
    function paintTabs() {
      // The tab numbers follow the list. The review and completing always use every product.
      const hide = !state.showInactive;
      const inactive = hide ? count.inactive || 0 : 0;
      const inactiveCounted = hide ? count.inactive_counted || 0 : 0;
      const products = count.products - inactive, counted = count.counted - inactiveCounted;
      $("#ic-tabs").innerHTML = tabsHtml([["all", "All", products], ["counted", "Counted", counted], ["uncounted", "Uncounted", products - counted]], state.tab);
      const note = $("#ic-hidden-inactive");
      if (note) note.textContent = inactive ? many(inactive, "inactive product") + (inactive === 1 ? " is" : " are") + " hidden. They are still in this count, and the review includes them." : "";
    }
    function lineHtml(r) {
      const change = count.show_expected && r.counted && r.difference ? ' <em class="' + (r.difference < 0 ? "minus" : "plus") + '">' + signed(r.difference) + "</em>" : "";
      return '<tr data-item="' + esc(r.item_code) + '"><td>' + productHtml(r, (r.counted_by ? " · " + esc(r.counted_by) : "") + (r.stock_moved ? ' · <b class="ic-warn">Stock moved while counting. Count it again.</b>' : "")) + "</td>" +
        (count.show_expected ? '<td class="n">' + num(r.expected_qty) + "</td>" : "") +
        '<td class="n"><input class="ic-counted" inputmode="decimal" aria-label="Counted ' + esc(r.item_name) + '" placeholder="–" value="' + (r.counted ? esc(Number(r.counted_qty)) : "") + '"' + (r.posted ? " disabled" : "") + ">" + change + "</td>" +
        '<td class="n">' + (r.counted && !r.posted ? '<button type="button" class="ic-link" data-again>Count again</button>' : "") + "</td></tr>";
    }
    function paintList() {
      $("#ic-list").innerHTML = state.rows.length
        ? '<div class="ic-scroll"><table><thead><tr><th>Product</th>' + (count.show_expected ? '<th class="n">Expected</th>' : "") + '<th class="n">Counted</th><th></th></tr></thead><tbody>' + state.rows.map(lineHtml).join("") + "</tbody></table></div>" + (state.more ? '<button class="btn" id="ic-more">Show more</button>' : "")
        : '<p class="ic-empty">' + (state.tab === "uncounted" ? "Everything here is counted." : "No products here yet.") + "</p>";
      if ($("#ic-more")) guard($("#ic-more"), () => loadList(true));
    }
    let listAsked = 0;
    async function loadList(more, quiet) {
      const asked = ++listAsked;
      const data = await call("list_lines", { name, view: state.tab, search: state.search, start: more ? state.rows.length : 0, show_inactive: state.showInactive ? 1 : 0 });
      if (!alive() || asked !== listAsked) return;
      // Don't paint over a number that somebody is typing.
      if (quiet && root.querySelector(".ic-counted:focus")) return;
      state.rows = more ? state.rows.concat(data.rows) : data.rows;
      state.more = data.more;
      paintList();
    }
    async function loadMine() {
      const rows = await call("my_entries", { name });
      if (!alive()) return;
      $("#ic-mine").innerHTML = rows.length ? rows.map((r) => '<div class="ic-entry"><b>' + num(r.qty) + "</b><span>" + esc(r.item_name || r.item_code) + '</span><button type="button" class="ic-link" data-entry="' + esc(r.name) + '" aria-label="Remove ' + esc(r.item_name) + '">Remove</button></div>').join("") : '<p class="ic-empty">Nothing yet.</p>';
    }
    async function loadTotals() {
      const fresh = await call("get_count", { name });
      if (!alive()) return;
      if (fresh.status !== "Counting") return route();
      count = fresh;
      paintTabs();
    }
    const saved = (text) => { const el = $("#ic-saved"); if (el) el.textContent = text; };
    async function refresh(quiet) {
      await Promise.all([loadTotals(), loadMine(), state.rows.length <= 50 || !quiet ? loadList(false, quiet) : null]);
    }
    let changed;
    const refreshSoon = () => { clearTimeout(changed); changed = setTimeout(() => alive() && refresh(true).catch(() => {}), 300); };
    // Put the line that was just counted in view, without waiting for the list.
    function showLine(line) {
      if (!line) return;
      const i = state.rows.findIndex((r) => r.item_code === line.item_code);
      if (i >= 0) state.rows[i] = line;
      // A scanned inactive product stays out of the list while inactive products are hidden.
      else if (state.tab !== "uncounted" && (state.showInactive || !line.inactive)) state.rows.unshift(line);
      if (!root.querySelector(".ic-counted:focus")) {
        paintList();
        const row = [...root.querySelectorAll("tr[data-item]")].find((tr) => tr.dataset.item === line.item_code);
        if (row) row.classList.add("ic-flash");
      }
    }

    /* problems stay until someone closes them: the person may be looking at the shelf */
    function problem(text) {
      beep();
      if (!alive()) return window.rsAlert(text);
      const p = document.createElement("p");
      p.className = "ic-error";
      p.textContent = text + " ";
      const close = document.createElement("button");
      close.type = "button";
      close.className = "ic-link";
      close.textContent = "Close";
      close.onclick = () => p.remove();
      p.appendChild(close);
      $("#ic-problems").appendChild(p);
    }

    /* sending */
    function send(job) {
      queue.push({ scan_id: newId(), ...job });
      work();
    }
    async function work() {
      if (sending) return;
      sending = true;
      while (queue.length) {
        const { method, label, done, ...args } = queue[0];
        saved("Saving" + (queue.length > 1 ? " " + queue.length : "") + "…");
        try {
          const answer = await call(method, args);
          if (answer.not_included) {
            beep();
            const yes = await window.rsConfirm(answer.not_included.item_name + " isn't in this partial count. Add it?");
            if (yes) { queue[0].add_product = 1; continue; }
          } else if (answer.choices) {
            if (answer.choices.length && queue.length === 1 && alive() && !code.value) { code.value = args.text; showChoices(answer.choices, args.qty); }
            else problem("Not counted: " + label + (answer.choices.length ? " fits several products. Search for it and choose one." : " wasn't found."));
          } else if (alive()) {
            showLine(answer.line);
            refreshSoon();
          }
        } catch (e) {
          if (e instanceof Offline) {
            saved(e.message + " " + queue.length + " waiting to be saved. Keep this page open, it tries again by itself.");
            await new Promise((r) => setTimeout(r, 3000));
            continue;
          }
          problem("Not counted: " + label + ". " + e.message);
        }
        queue.shift();
        if (!queue.length) saved("Saved " + new Date().toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" }));
      }
      sending = false;
    }

    /* the search box */
    let typing, searched = 0, choices = [];
    function showChoices(rows) {
      choices = rows;
      drop.innerHTML = rows.length ? rows.map((r, i) => '<button type="button" data-pick="' + i + '">' + esc(r.item_name) + " <small>" + esc(r.item_code) + (r.inactive ? " · Inactive" : "") + "</small></button>").join("") : "<p>Nothing found.</p>";
      drop.hidden = false;
    }
    const closeDrop = () => { clearTimeout(typing); searched++; drop.hidden = true; };
    code.oninput = () => {
      state.picked = null;
      clearTimeout(typing);
      typing = setTimeout(async () => {
        const text = code.value.trim();
        const asked = ++searched;
        if (text.length < 2) { drop.hidden = true; return; }
        try {
          const data = await call("find_products", { name, text });
          if (asked === searched && alive()) showChoices(data.rows);
        } catch (e) {}
      }, 300);
    };
    function clear() {
      closeDrop();
      state.picked = null;
      code.value = "";
      qty.value = "1";
      code.focus();
    }
    function pick(row) {
      closeDrop();
      state.picked = row;
      code.value = row.item_name;
      qty.focus();
      qty.select();
    }
    drop.onclick = (e) => { const b = e.target.closest("[data-pick]"); if (b) pick(choices[Number(b.dataset.pick)]); };
    code.onkeydown = (e) => {
      if (e.key === "Escape") closeDrop();
      if (e.key === "ArrowDown" && !drop.hidden) { e.preventDefault(); const first = drop.querySelector("button"); if (first) first.focus(); }
    };
    drop.onkeydown = (e) => {
      const move = { ArrowDown: "nextElementSibling", ArrowUp: "previousElementSibling" }[e.key];
      if (move) { e.preventDefault(); (e.target[move] || code).focus(); }
      if (e.key === "Escape") { closeDrop(); code.focus(); }
    };
    $(".ic-scan").onsubmit = async (e) => {
      e.preventDefault();
      const text = code.value.trim();
      const amount = qty.value.trim().replace(",", ".");
      if (!text) return code.focus();
      if (!(Number(amount) > 0)) { problem("Enter a quantity above zero."); return qty.select(); }
      const fromScan = document.activeElement === code;
      if (state.picked) {
        send({ method: "add_count", name, item_code: state.picked.item_code, qty: amount, label: state.picked.item_name });
        return clear();
      }
      if (quick.checked || !fromScan) {
        send({ method: "add_count", name, text, qty: amount, label: text });
        return clear();
      }
      closeDrop();
      try {
        const data = await call("find_products", { name, text });
        if (!alive() || code.value.trim() !== text) return;
        if (data.exact) pick(data.rows[0]); else showChoices(data.rows);
      } catch (err) { fail(err); }
    };
    quick.onchange = () => { try { localStorage.setItem("retail_count_quick", quick.checked ? "1" : "0"); } catch (e) {} code.focus(); };

    /* the list */
    $("#ic-tabs").onclick = (e) => { const b = e.target.closest("[data-tab]"); if (b) { state.tab = b.dataset.tab; paintTabs(); loadList().catch(fail); } };
    $("#ic-show-inactive").onchange = (e) => {
      state.showInactive = e.target.checked;
      paintTabs();
      loadList().catch(fail);
    };
    let filtering;
    $("#ic-filter").oninput = (e) => { state.search = e.target.value; clearTimeout(filtering); filtering = setTimeout(() => loadList().catch(fail), 300); };
    $("#ic-list").addEventListener("change", (e) => {
      const box = e.target.closest(".ic-counted");
      if (!box) return;
      const item_code = box.closest("tr").dataset.item;
      const row = state.rows.find((r) => r.item_code === item_code);
      const value = box.value.trim().replace(",", ".");
      if (value === "" || !(Number(value) >= 0)) { box.value = row.counted ? Number(row.counted_qty) : ""; return; }
      send({ method: "set_counted", name, item_code, qty: value, label: row.item_name });
    });
    $("#ic-list").addEventListener("keydown", (e) => { if (e.key === "Enter" && e.target.matches(".ic-counted")) { e.target.blur(); code.focus(); } });
    $("#ic-list").addEventListener("click", async (e) => {
      const b = e.target.closest("[data-again]");
      if (!b) return;
      const row = state.rows.find((r) => r.item_code === b.closest("tr").dataset.item);
      if (!(await window.rsConfirm("Clear what was counted for " + row.item_name + ", also by other people, and count it again?"))) return;
      try { await call("count_again", { name, item_code: row.item_code }); await refresh(); } catch (err) { fail(err); }
      code.focus();
    });
    $("#ic-mine").addEventListener("click", async (e) => {
      const b = e.target.closest("[data-entry]");
      if (!b || b.disabled) return;
      b.disabled = true;
      try { await call("remove_entry", { name, entry: b.dataset.entry }); await refresh(); } catch (err) { b.disabled = false; fail(err); }
      code.focus();
    });

    paintTabs();
    await Promise.all([loadList(), loadMine()]);
    if (!alive()) return;
    code.focus();
    // Other computers count too.
    timer = setInterval(() => { if (!document.hidden && !queue.length) refresh(true).catch(() => {}); }, REFRESH);
  }

  function detailsHtml(count) {
    const s = count.selection || {};
    const parts = [["Suppliers", s.suppliers], ["Brands", s.brands], ["Item groups", s.item_groups], ["Products", s.items]].filter((p) => p[1]).map((p) => p[0] + ": " + p[1].slice(0, 20).join(", ") + (p[1].length > 20 ? " and " + (p[1].length - 20) + " more" : ""));
    return '<details class="ic-details"><summary>' + esc(count.store) + " · " + esc(count.count_type) + " count</summary><p>" + [when(count.start_at), count.include_inactive ? "Includes inactive products" : "", ...parts, count.completed_by ? "Completed by " + count.completed_by + ", " + when(count.completed_on) : "", count.name].filter(Boolean).map(esc).join("<br>") + "</p></details>";
  }

  function plannedPage(count) {
    root.innerHTML = '<main class="main"><button class="ic-back" data-go="">← Inventory counts</button><div class="rs-page-head"><div><h1>' + esc(count.title) + "</h1>" + detailsHtml(count) + '</div><div class="ic-actions">' +
      (count.can_complete ? '<button class="btn ic-danger" id="ic-discard">Discard</button>' : "") + '<button class="btn primary" id="ic-start">Start count</button></div></div><p>Planned for ' + esc(when(count.start_at)) + ". The products are loaded when the count starts.</p></main>";
    guard($("#ic-start"), async () => { await call("start_count", { name: count.name }); route(); });
    if ($("#ic-discard")) guard($("#ic-discard"), () => discard(count));
  }

  async function discard(count) {
    if (!(await window.rsConfirm("Discard this count? No stock changes, and it can't be opened again."))) return;
    await call("cancel_count", { name: count.name });
    go(null, true);
  }

  /* ---------- review ---------- */

  const HINTS = {
    uncounted: ["Nobody counted these products.", " Their stock will be set to 0, unless you exclude them."],
    unmatched: ["More or less was counted than expected. Check these again if you can.", ""],
    matched: ["The counted quantity is what was expected.", ""],
    excluded: ["The stock of these products will stay as it is.", ""],
    all: ["Every product in this count.", ""],
  };

  async function reviewPage(count, mine) {
    const name = count.name;
    const open = count.status === "Counting";
    if (!count.can_manage) return resultPage(count, mine);
    const state = { tab: "unmatched", search: "", rows: [], data: null };
    root.innerHTML = '<main class="main"><button class="ic-back" data-go="">← Inventory counts</button><div class="rs-page-head"><div><h1>' + esc(count.title) + "</h1>" + detailsHtml(count) + '</div><div class="ic-actions">' +
      (open ? (count.can_complete ? '<button class="btn ic-danger" id="ic-discard">Discard</button>' : "") + '<button class="btn" data-go="count=' + encodeURIComponent(name) + '">Continue</button>' + (count.can_complete ? '<button class="btn primary" id="ic-complete">Complete</button>' : "") : '<span class="ic-status">' + esc(count.status) + "</span>") + "</div></div>" +
      (open && !count.can_complete ? "<p>Only a Store Manager can complete this count.</p>" : "") +
      (count.error ? '<p class="ic-error" role="alert">The stock was not fully updated: ' + esc(count.error) + "</p>" : "") +
      '<div id="ic-notes"></div><div id="ic-tabs"></div><p id="ic-hint"></p><div class="ic-listsearch"><input id="ic-filter" type="search" placeholder="Find in this list" aria-label="Find in this list"></div><div id="ic-list"></div></main>';
    const alive = () => mine === view;
    const money = (v) => { try { return (Number(v) || 0).toLocaleString(undefined, { style: "currency", currencyDisplay: "narrowSymbol", currency: state.data.currency || "USD" }); } catch (e) { return num(v); } };

    function paint() {
      const d = state.data;
      const editable = open && count.can_complete;
      $("#ic-tabs").innerHTML = tabsHtml([["uncounted", "Uncounted", d.totals.uncounted], ["unmatched", "Unmatched", d.totals.unmatched], ["matched", "Matched", d.totals.matched], ["excluded", "Excluded", d.totals.excluded], ["all", "All", d.totals.all]], state.tab);
      const hint = HINTS[state.tab];
      $("#ic-hint").innerHTML = open ? esc(hint[0]) + "<strong>" + esc(hint[1]) + "</strong>" : "";
      const notes = [];
      if (count.status === "Updating Stock") notes.push('<div class="ic-note">The stock is being updated. This can take a few minutes for a large count, and you can leave this page. ' + (count.can_complete ? '<button class="ic-link" id="ic-continue">It has stopped? Start it again</button>' : "") + "</div>");
      if (d.moved && open) notes.push('<div class="ic-note">' + num(d.moved) + (d.moved === 1 ? " product was" : " products were") + " sold or received between two scans, so the difference can be wrong. Count again those marked below.</div>");
      if (d.tracked) notes.push('<div class="ic-note">' + num(d.tracked) + " products with batch or serial numbers aren't in this count. Count those in the Desk.</div>");
      d.blocked.forEach((b) => notes.push('<div class="ic-note">' + esc(b.reason) + " This count can't be completed with the " + many(b.products, "product") + " this is about. " + (editable ? '<button class="ic-link" data-leave-out="' + esc(b.handler) + '">Exclude them</button>' : "") + "</div>"));
      [...new Set(d.documents.map((x) => x.doctype))].forEach((type) => {
        const link = (x) => '<a href="/desk/' + type.toLowerCase().replace(/ /g, "-") + "/" + encodeURIComponent(x.name) + '">' + esc(x.name) + "</a>";
        [[0, "waiting for approval"], [1, ""], [2, "cancelled"]].forEach(([state, words]) => {
          const some = d.documents.filter((x) => x.doctype === type && x.docstatus === state);
          if (some.length) notes.push('<div class="ic-note">' + esc(type) + (words ? ", " + words : "") + ": " + some.map(link).join(", ") + (state ? "" : ". This stock hasn't changed yet.") + "</div>");
        });
      });
      $("#ic-notes").innerHTML = notes.join("");
      $("#ic-notes").querySelectorAll("[data-leave-out]").forEach((b) => guard(b, async () => {
        if (!(await window.rsConfirm("Exclude these products? Their stock stays as it is."))) return;
        await call("exclude", { name, handler: b.dataset.leaveOut });
        await load();
      }));
      if ($("#ic-continue")) guard($("#ic-continue"), async () => { await call("continue_update", { name }); route(); });
      const all = state.rows.length > 0 && state.rows.every((r) => r.excluded);
      $("#ic-list").innerHTML = state.rows.length
        ? '<div class="ic-scroll"><table class="ic-review"><thead><tr>' + (editable ? '<th class="c"><input type="checkbox" id="ic-all" aria-label="Exclude everything in this list"' + (all ? " checked" : "") + "></th>" : "") + '<th>Product</th><th class="n">Expected</th><th class="n">Total</th><th class="n">Units</th><th class="n">Cost</th></tr></thead><tbody>' +
          state.rows.map((r) => '<tr data-item="' + esc(r.item_code) + '" class="' + (r.excluded ? "ic-excluded" : "") + '">' + (editable ? '<td class="c"><input type="checkbox" data-exclude aria-label="Exclude ' + esc(r.item_name) + '"' + (r.excluded ? " checked" : "") + (r.posted ? " disabled" : "") + "></td>" : "") +
            "<td>" + productHtml(r, (r.owner_name ? " · Consigned by " + esc(r.owner_name) : "") + (r.stock_moved ? ' · <b class="ic-warn">Stock moved while counting</b>' : "") + (r.error ? ' · <b class="ic-warn">' + esc(r.error) + "</b>" : "")) + "</td>" +
            '<td class="n">' + num(r.expected_qty) + '</td><td class="n">' + (r.counted ? num(r.counted_qty) : "–") + '</td><td class="n">' + (r.difference ? signed(r.difference) : "0") + '</td><td class="n">' + money(r.cost) + "</td></tr>").join("") +
          "</tbody><tfoot><tr>" + (editable ? "<td></td>" : "") + '<td>Total of this list</td><td></td><td></td><td class="n">' + signed(d.units) + '</td><td class="n">' + money(d.cost) + "</td></tr></tfoot></table></div>" +
          (editable ? '<p class="ic-empty">Tick a product to exclude it. Its stock stays as it is.</p>' : "") + (d.more ? '<button class="btn" id="ic-more">Show more</button>' : "")
        : '<p class="ic-empty">No products here.</p>';
      if ($("#ic-more")) guard($("#ic-more"), () => load(true));
      if ($("#ic-all")) $("#ic-all").onchange = async (e) => {
        const on = e.target.checked;
        const n = state.search ? "every product that this search finds" : "all " + num(d.totals[state.tab]) + " products in this list";
        if (await window.rsConfirm((on ? "Exclude " : "Include ") + n + "?")) {
          try { await call("exclude", { name, tab: state.tab, search: state.search, excluded: on ? 1 : 0 }); } catch (err) { fail(err); }
        }
        load().catch(fail);
      };
    }
    let asked = 0;
    async function load(more) {
      const my = ++asked;
      const data = await call("get_review", { name, tab: state.tab, search: state.search, start: more ? state.rows.length : 0 });
      if (!alive() || my !== asked) return;
      state.rows = more ? state.rows.concat(data.rows) : data.rows;
      state.data = data;
      paint();
    }
    $("#ic-tabs").onclick = (e) => { const b = e.target.closest("[data-tab]"); if (b) { state.tab = b.dataset.tab; load().catch(fail); } };
    let filtering;
    $("#ic-filter").oninput = (e) => { state.search = e.target.value; clearTimeout(filtering); filtering = setTimeout(() => load().catch(fail), 300); };
    $("#ic-list").addEventListener("change", async (e) => {
      if (!e.target.matches("[data-exclude]")) return;
      e.target.disabled = true;
      try { await call("exclude", { name, item_code: e.target.closest("tr").dataset.item, excluded: e.target.checked ? 1 : 0 }); } catch (err) { fail(err); }
      load().catch(fail);
    });
    if ($("#ic-discard")) guard($("#ic-discard"), () => discard(count));
    if ($("#ic-complete")) guard($("#ic-complete"), async () => {
      if (queue.length) throw new Error("Some scans aren't saved yet. Wait a moment.");
      await load(); // other people may have counted since the page was opened
      const d = state.data;
      let zero = d.to_zero ? num(d.to_zero) + (d.to_zero === 1 ? " product that nobody counted will be set to 0. " : " products that nobody counted will be set to 0. ") : "";
      // Inactive products can be hidden while counting, so say how many of them this includes.
      if (d.to_zero && d.inactive_to_zero) zero += num(d.inactive_to_zero) + " of them " + (d.inactive_to_zero === 1 ? "is an inactive product" : "are inactive products") + ". ";
      if (!(await window.rsConfirm(zero + "The stock of " + many(d.totals.all - d.totals.excluded, "product") + " in total becomes what was counted" + (d.totals.excluded ? ", and " + many(d.totals.excluded, "excluded product") + " will not change" : "") + ". Complete the count?"))) return;
      await call("complete_count", { name, to_zero: d.to_zero });
      go({ count: name }, true);
    });
    await load();
    if (alive() && count.status === "Updating Stock") watch(name, mine);
  }

  function watch(name, mine) {
    timer = setInterval(async () => {
      try {
        const fresh = await call("get_count", { name });
        if (mine === view && fresh.status !== "Updating Stock") route();
      } catch (e) {}
    }, REFRESH);
  }

  // For people who count but don't manage: only the state.
  function resultPage(count, mine) {
    root.innerHTML = '<main class="main"><button class="ic-back" data-go="">← Inventory counts</button><div class="rs-page-head"><div><h1>' + esc(count.title) + "</h1>" + detailsHtml(count) + '</div><span class="ic-status">' + esc(count.status) + "</span></div><p>" + num(count.counted) + " of " + num(count.products) + " products were counted, " + num(count.pieces) + " pieces in total.</p>" + "</main>";
    if (count.status === "Updating Stock") watch(count.name, mine);
  }

  route();
})();
