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
    registerPick: null,
    stock: {}, // what the register's store had of each SKU when last asked
  };

  function emptyCart() {
    return {
      items: [], customer: null, customer_name: null, remarks: "", coupon_code: "",
      additional_discount_percentage: 0, discount_amount: 0, taxes_and_charges: undefined,
      payments: [], name: null, park_note: "", pricing_rule: null, pricing_rule_title: null,
      discount_log: [], expanded: null, exchange: null,
      // Tells the customer display which sale it shows, for a customer who adds themselves to it.
      sale_key: Math.random().toString(36).slice(2) + Date.now().toString(36),
    };
  }
  function deviceId() {
    let id = localStorage.getItem(DEVICE_KEY);
    if (!id) { id = "dev-" + Math.random().toString(36).slice(2) + Date.now(); localStorage.setItem(DEVICE_KEY, id); }
    return id;
  }
  function showRegisterError(message) {
    window.rsRegisterError(message || "Request failed");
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
      const clean = String(msg)
        .replace(/<br\s*\/?>/gi, "\n")
        .replace(/<\/(?:p|div|li)>/gi, "\n")
        .replace(/<[^>]+>/g, "")
        .split(/\r?\n/)
        .map((line) => line.trim())
        .filter(Boolean)
        .join("\n");
      showRegisterError(clean);
      if (typeof openingLocked === "function" && state.boot && state.boot.opening_status &&
          (/must be closed before selling/.test(clean) || /POS Opening Entry/.test(clean))) {
        checkOpeningStatus();
      }
      throw new Error(clean);
    }
    return data.message;
  }
  const money = (v) => (Number(v) || 0).toLocaleString("en-CA", { style: "currency", currency: (state.boot && state.boot.currency) || "CAD" });
  const esc = (v) => String(v == null ? "" : v).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  // "#" would cut the address of a picture short.
  const picture = (src) => src
    ? `<img class="rs-thumb" src="${esc(src).replace(/#/g, "%23")}" alt="">`
    : '<i class="rs-thumb rs-no-picture"></i>';
  // A picture whose file is gone becomes an empty tile.
  root.addEventListener("error", (e) => {
    if (e.target.classList && e.target.classList.contains("rs-thumb")) e.target.outerHTML = picture("");
  }, true);
  function taxLabel(t) {
    const description = String(t.description || "").trim();
    if (t.charge_type === "Actual") return description;
    const suffix = /(?:\s*@\s*|\s*\(\s*|\s*,\s*|\s+-\s+|\s+)(\d+(?:\.\d+)?)\s*%?\s*\)?\s*$/;
    let rate = t.rate;
    let name = description;
    if (rate === undefined || rate === null || rate === "") {
      const found = description.match(suffix);
      if (!found) return description ? "Tax " + description : "Tax";
      rate = found[1];
    }
    rate = Number(rate);
    if (!Number.isFinite(rate)) return description || "Tax";
    let match = name.match(suffix);
    while (match && Number(match[1]) === rate) {
      name = name.slice(0, match.index).trim();
      if (name.startsWith("Tax (") && !name.endsWith(")")) name = name.slice(5).trim();
      match = name.match(suffix);
    }
    return (name.replace(/\s*@\s*$/, "") || "Tax") + " " + rate + "%";
  }

  const returnLines = () => (state.cart.exchange && state.cart.exchange.return_items) || [];
  const hasReturn = () => returnLines().length > 0;
  const cartEmpty = () => !state.cart.items.length && !hasReturn();
  const itemCount = () => state.cart.items.reduce((n, i) => n + Number(i.qty || 0), 0);

  function cartPayload() {
    const { expanded, ...cart } = state.cart;
    return {
      ...cart,
      exchange: hasReturn() ? {
        original: cart.exchange.original,
        return_items: returnLines().map((i) => ({ row: i.row, qty: i.qty })),
        refund_mode: cart.exchange.refund_mode || null,
      } : null,
      pos_profile: state.boot.pos_profile,
      device_id: deviceId(),
      customer: state.cart.customer || state.boot.customer,
    };
  }


  async function applyCustomer(customer, customerName) {
    state.cart.customer = customer;
    state.cart.customer_name = customerName;
    if (state.cart.coupon_code || state.cart.pricing_rule) {
      try {
        const rules = await call("retail_store.pos.register_discounts.list_selectable_discounts", { pos_profile: state.boot.pos_profile, customer: customer || state.boot.customer, with_products: 1 });
        const code = (state.cart.coupon_code || "").toUpperCase();
        const rule = state.cart.pricing_rule;
        const ok = (rules || []).some((r) => !r.reason && ((rule && r.name === rule) || (code && String(r.coupon_code || "").toUpperCase() === code)));
        if (!ok) {
          Object.assign(state.cart, withoutPicked());
          rsAlert("The discount was removed because it is not available for this customer.");
        }
      } catch (e) { rsAlert(e.message); }
    }
    await price();
    render();
  }

  async function price() {
    const round = state.priceRound = (state.priceRound || 0) + 1;
    if (cartEmpty()) { state.priced = { items: [], grand_total: 0, net_total: 0, taxes: [], item_count: 0 }; render(); return; }
    const cart = state.cart;
    const priced = await call("retail_store.pos.register.price_cart", { cart: cartPayload() });
    // A customer can join while the sale is being priced: only the newest answer counts.
    if (state.cart !== cart || round !== state.priceRound) return;
    state.priced = priced;
    rememberStock(priced.items);
    // A successful re-price means the cart is valid, so drop any stale refusal.
    if (typeof window !== "undefined" && window.rsClearRegisterError) window.rsClearRegisterError();
    render();
  }

  // Customer display: a customer can add themselves to the sale there (customer_join.py).
  async function callDisplay(method, args) {
    const res = await fetch("/api/method/retail_store.pos.customer_join." + method, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Frappe-CSRF-Token": csrf },
      body: JSON.stringify(args),
    });
    if (!res.ok) throw new Error("The customer display could not be reached.");
    return (await res.json()).message;
  }
  // Pricing shows a sale with products there. One without products is shown from here.
  let emptyShown = "";
  function showEmptySale() {
    if (!state.boot || !state.boot.shift || !["sell", "pay"].includes(state.page)) return;
    if (!cartEmpty()) { emptyShown = ""; return; }
    const args = { pos_profile: state.boot.pos_profile, sale_key: state.cart.sale_key, customer: state.cart.customer };
    const wanted = JSON.stringify(args);
    if (wanted === emptyShown) return;
    emptyShown = wanted;
    callDisplay("show_empty_sale", args).catch(() => { if (emptyShown === wanted) emptyShown = ""; });
  }
  function canTakeCustomer() {
    const cart = state.cart;
    if (!state.boot || !state.boot.shift || !["sell", "pay"].includes(state.page)) return false;
    if (busy || state.modal || state.cardWait || state.cardStarting || openingLocked()) return false;
    if (cart.exchange || (cart.payments || []).length) return false;
    if (cart.customer && cart.customer !== state.boot.customer) return false;
    if (document.querySelector("#rs-dialog-host .rs-modal")) return false;
    // The page is drawn again with the customer, so wait until a field being typed in is done.
    const field = document.activeElement;
    return !(field && root.contains(field) && field.id !== "search" && field.matches("input, textarea") && field.value !== field.defaultValue);
  }
  let checkingDisplay = false;
  async function takeJoinedCustomer() {
    if (checkingDisplay || document.hidden || !canTakeCustomer()) return;
    checkingDisplay = true;
    const cart = state.cart;
    try {
      const found = await callDisplay("get_waiting_customer", { pos_profile: state.boot.pos_profile, sale_key: cart.sale_key });
      if (found && state.cart === cart && canTakeCustomer()) await applyCustomer(found.customer, found.customer_name);
    } catch (e) { /* asked again in a moment */ } finally { checkingDisplay = false; }
  }

  // The register chosen on this computer. It ends with the opening it was chosen for, so the
  // page asks again at the next one. The customer display reads it too.
  const REGISTER_KEY = "rs-register-choice";
  function readRegisterChoice() {
    try { return JSON.parse(localStorage.getItem(REGISTER_KEY) || "null"); } catch (e) { return null; }
  }
  function forgetRegister() {
    state.registerPick = null;
    localStorage.removeItem(REGISTER_KEY);
  }
  function rememberRegister() {
    if (!state.boot.shift) return;
    state.registerPick = null;
    localStorage.setItem(REGISTER_KEY, JSON.stringify({ pos_profile: state.boot.pos_profile, opening: state.boot.shift.name }));
  }
  function bootArgs() {
    if (state.registerPick) return { pos_profile: state.registerPick };
    return readRegisterChoice() || {};
  }
  function registerPicker() {
    const rows = state.boot.registers || [];
    return '<p>Which register are you working on?</p><div class="rs-register-choices">' + rows.map((r) =>
      '<button type="button" class="rs-btn rs-register-choice" data-register="' + esc(r.name) + '">' +
      '<span><strong>' + esc(r.name) + '</strong>' + (r.store ? '<small>' + esc(r.store) + '</small>' : '') + '</span>' +
      '<span class="rs-register-state"><span class="rs-status-badge ' + (r.open ? 'open">Open' : 'closed">Closed') + '</span>' +
      (r.open ? '<small>Opened by ' + esc(r.opened_by) + ', ' + esc(formatRegisterTime(r.opened_at)) + '</small>' : '') +
      '</span></button>').join("") + '</div>';
  }
  async function pickRegister(name) {
    state.registerPick = name;
    const url = new URL(location.href);
    if (["open", "sell"].includes(url.searchParams.get("view"))) {
      url.searchParams.delete("view");
      history.replaceState(null, "", url.pathname + url.search + url.hash);
    }
    // An open register goes straight to selling, a closed one to its opening count.
    state.page = "sell";
    await boot();
  }
  async function changeRegister() {
    if (state.cardWait || state.cardStarting || !cartEmpty()) {
      showRegisterError("Finish, park or discard this sale before changing the register.");
      return;
    }
    forgetRegister();
    state.page = "open";
    await boot();
  }

  function parkedKey() {
    return "rs-parked:" + ((state.boot && state.boot.pos_profile) || "register") + ":" + deviceId();
  }
  function readParked() {
    try { return JSON.parse(localStorage.getItem(parkedKey()) || "[]") || []; }
    catch (e) { return []; }
  }
  function writeParked(rows) {
    localStorage.setItem(parkedKey(), JSON.stringify(rows || []));
    state.parked = rows || [];
  }
  async function refreshParked() {
    // Parked times are stored as UTC ISO stamps in this browser and shown in
    // the browser's own time zone data, so they don't depend on the server clock.
    const local = readParked();
    state.parked = local;
    // A sale that was being paid when the page closed is a draft on the server.
    let drafts = [];
    try {
      if (state.boot.shift) drafts = await call("retail_store.pos.register.list_parked", { pos_profile: state.boot.pos_profile, device_id: deviceId() });
    } catch (e) { return; }
    const known = local.map((p) => p.draft).concat([state.cart && state.cart.name]);
    state.parked = local.concat((drafts || []).filter((d) => !known.includes(d.name)).map((d) => Object.assign(d, { on_server: 1 })));
  }


  async function loadReturnSource() {
    const raw = new URLSearchParams(location.search).get("return_against");
    if (!raw) return;
    // Only once: a reload after the return starts a new sale.
    history.replaceState(null, "", location.pathname);
    const name = raw.includes(":") ? raw.slice(raw.indexOf(":") + 1) : raw;
    try {
      const src = await call("retail_store.pos.exchange.get_return_source", { name, pos_profile: state.boot.pos_profile });
      state.returnSource = src;
      state.cart.exchange = { original: src.name, return_items: [], refund_mode: null };
      state.cart.customer = src.customer;
      state.cart.customer_name = src.customer_name;
      state.page = "sell";
    } catch (e) { rsAlert(e.message); }
  }


  async function restoreCardDraft() {
    if (!state.boot || !state.boot.pos_profile) return;
    const params = new URLSearchParams(location.search);
    if (["history", "open", "cash"].includes(params.get("view")) || params.get("return_against")) return;
    let draft = null;
    try {
      draft = await call("retail_store.pos.helcim.open_card_attempt", { pos_profile: state.boot.pos_profile, device_id: deviceId() });
    } catch (e) { return; }
    if (!draft || !draft.name) return;
    const cart = draft.cart || {};
    state.cart = Object.assign(emptyCart(), cart, { name: draft.name, payments: draft.payments || cart.payments || [] });
    state.priced = draft;
    state.page = "pay";
    if (draft.card_status === "Timed Out" || draft.card_status === "Pending") {
      state.cardWait = {
        transaction: draft.transaction,
        amount: draft.card_amount,
        timedOut: draft.card_status === "Timed Out",
        unknown: draft.card_status === "Timed Out",
        deadline: Date.now() + cardTimeoutSeconds(draft.timeout_seconds) * 1000,
        timeoutSeconds: cardTimeoutSeconds(draft.timeout_seconds)
      };
      if (draft.card_status === "Pending") scheduleCardPoll();
    }
  }

  // Opening status: begin
  let openingRequest = null;
  let openingTimer = null;
  let openingGeneration = 0;
  let openingDeadline = 0;
  let openingLastFocus = 0;

  function openingLocked() {
    const s = state.boot && state.boot.opening_status;
    if (!s) return false;
    return !!s.blocked || s.status === "outdated" ||
      (!!state.openingInterrupted && (s.status === "closed" || s.status === "missing"));
  }

  function openingCrossedMidnight() {
    const s = state.boot && state.boot.opening_status;
    return !!(s && s.status === "ok" && openingDeadline && Date.now() >= openingDeadline);
  }

  function openingMessage(s) {
    if (!s) return "";
    if (s.status === "outdated") {
      return "This register was opened on " + formatSiteDate(s.period_start_date) +
        " and must be closed before selling. Close register, then open a new one";
    }
    return s.message || "";
  }

  function updateRegisterMenu(isOpen) {
    if (typeof document === "undefined" || !document.querySelectorAll) return;
    document.querySelectorAll("[data-register-menu]").forEach((link) => {
      link.dataset.registerMenu = isOpen ? "open" : "closed";
      link.classList.toggle("rs-menu-register-open", !!isOpen);
      link.classList.toggle("rs-menu-register-closed", !isOpen);
      link.title = isOpen ? (link.dataset.titleOpen || "Register open") : (link.dataset.titleClosed || "Register closed");
    });
  }

  function syncRegisterMenu() {
    if (!state.boot) return;
    const s = state.boot.opening_status;
    const isOpen = !!(state.boot.pos_profile && state.boot.shift &&
      (s ? s.status === "ok" && !openingLocked() && !openingCrossedMidnight() : !openingLocked()));
    updateRegisterMenu(isOpen);
  }

  function setOpeningStatus(s) {
    if (!state.boot || !s) return false;
    const previous = state.boot.opening_status;
    const wasLocked = openingLocked();
    if ((previous && previous.opening && (s.status === "closed" || s.status === "missing")) ||
        (wasLocked && (s.status === "closed" || s.status === "missing"))) {
      state.openingInterrupted = true;
    }
    if (s.status === "ok") state.openingInterrupted = false;
    state.boot.opening_status = s;
    openingDeadline = s.ms_to_midnight != null ? Date.now() + Number(s.ms_to_midnight) : 0;
    if (s.status === "closed" || s.status === "missing") {
      if (state.openingInterrupted) {
        state.boot.shift = null;
        state.boot.opening = null;
      }
    }
    clearTimeout(openingTimer);
    openingTimer = null;
    if (openingDeadline) {
      const delay = Math.min(Math.max(1000, openingDeadline - Date.now() + 250), 2147483647);
      openingTimer = setTimeout(() => {
        openingTimer = null;
        lockIfOpeningDayChanged();
        checkOpeningStatus();
      }, delay);
    }
    syncRegisterMenu();
    return wasLocked !== openingLocked() || !previous ||
      previous.status !== s.status || previous.opening !== s.opening ||
      previous.can_close !== s.can_close || previous.can_open !== s.can_open;
  }

  function lockIfOpeningDayChanged() {
    if (!openingCrossedMidnight()) return false;
    const s = state.boot.opening_status;
    s.status = "outdated";
    s.blocked = true;
    s.message = openingMessage(s);
    render();
    return true;
  }

  async function reloadOpeningBoot(previousLocked) {
    const fresh = await callQuietOpening("retail_store.pos.register.get_boot",
      state.boot && state.boot.pos_profile ? { pos_profile: state.boot.pos_profile } : bootArgs());
    state.boot = fresh;
    rememberRegister();
    setOpeningStatus(fresh.opening_status);
    if (previousLocked && fresh.opening_status && fresh.opening_status.status === "ok") {
      clearInterruptedSale();
    }
    return fresh;
  }

  function clearInterruptedSale() {
    if (state.cardWait || state.cardStarting || cartEmpty()) return;
    if ((state.cart.payments || []).length) {
      showRegisterError("This unfinished sale has payments from the previous register opening. Ask a Store Manager to check it before continuing.");
      return;
    }
    state.cart = emptyCart();
    if (state.boot.taxes_and_charges) state.cart.taxes_and_charges = state.boot.taxes_and_charges;
    state.priced = null;
    state.returnSource = null;
    state.modal = null;
    state.payAmount = "";
    if (state.page === "pay") state.page = "sell";
    showRegisterError("A new register is open. The unfinished sale from the previous opening was cleared.");
  }

  async function callQuietOpening(method, args) {
    const res = await fetch("/api/method/" + method, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Frappe-CSRF-Token": csrf },
      body: JSON.stringify(args || {}),
    });
    const data = await res.json();
    if (!res.ok || data.exc || data.exception || !data.message) throw new Error("Could not check the register opening.");
    return data.message;
  }

  function checkOpeningStatus() {
    if (!state.boot || !state.boot.opening_status || state.boot.choose_register) return Promise.resolve(null);
    if (openingRequest) return openingRequest;
    const generation = openingGeneration;
    const request = (async () => {
      try {
        const s = await callQuietOpening("retail_store.pos.opening_status.get_opening_status", {
          pos_profile: state.boot.pos_profile || null
        });
        if (generation !== openingGeneration) return state.boot.opening_status;
        const previous = state.boot.opening_status;
        const wasLocked = openingLocked();
        let changed;
        if (s.status === "ok" && previous &&
            (wasLocked || previous.opening !== s.opening)) {
          await reloadOpeningBoot(wasLocked);
          if (generation !== openingGeneration) return state.boot.opening_status;
          changed = true;
        } else {
          changed = setOpeningStatus(s);
        }
        if (changed) {
          redrawOpening();
          if (state.page === "open" && previous &&
              (previous.opening !== state.boot.opening_status.opening) && !state.cardWait) {
            render();
            loadOpenClose();
          }
        } else paintOpeningLock();
        return state.boot.opening_status;
      } catch (e) {
        if (generation === openingGeneration) {
          lockIfOpeningDayChanged();
          // Retry once a minute only after a failed midnight or background check.
          if (!openingTimer || openingDeadline && Date.now() >= openingDeadline) {
            clearTimeout(openingTimer);
            openingTimer = setTimeout(() => { openingTimer = null; checkOpeningStatus(); }, 60000);
          }
        }
        return null;
      } finally {
        if (openingRequest === request) openingRequest = null;
      }
    })();
    openingRequest = request;
    return request;
  }

  async function ensureOpeningCurrent() {
    if (!state.boot) return false;
    lockIfOpeningDayChanged();
    if (openingLocked()) { paintOpeningLock(); return false; }
    const s = await checkOpeningStatus();
    if (!s) {
      showRegisterError("Could not check the register opening. Try again.");
      return false;
    }
    return s.status === "ok" && !openingLocked();
  }

  function redrawOpening() {
    // Don't erase cash counts or interrupt an active card payment.
    if (["open", "cash", "history", "display"].includes(state.page) || state.cardWait) {
      paintOpeningLock();
      return;
    }
    if (state.page === "done") { paintOpeningLock(); return; }
    if (openingLocked() && state.modal) state.modal = null;
    const search = root.querySelector("#search");
    const value = search ? search.value : "";
    render();
    const next = root.querySelector("#search");
    if (next && !next.disabled) next.value = value;
  }

  function openingBanner() {
    const s = state.boot.opening_status;
    const closed = s.status === "closed" || s.status === "missing";
    let actions = "";
    let note = "";
    if (!closed) {
      if (s.can_close) {
        actions += '<a class="rs-btn primary" href="/register?view=open" data-opening-action="close">Close register</a>';
      } else {
        note = "<p>Ask a Store Manager or the cashier who opened this register to close it.</p>";
      }
    }
    if (s.can_open) {
      if (closed) actions += '<a class="rs-btn primary" href="/register?view=open" data-opening-action="open">Open new register</a>';
      else actions += '<button type="button" class="rs-btn" disabled title="Close the current register first">Open new register</button>';
    } else {
      note += "<p>A Store Manager needs to open the new register.</p>";
    }
    actions += '<button type="button" class="rs-btn" data-opening-action="check">Check again</button>';
    return '<div><strong>' + esc(openingMessage(s)) + '</strong></div>' + note +
      '<div class="rs-opening-actions">' + actions + '</div>';
  }

  function paintOpeningLock() {
    if (!state.boot) return;
    const locked = openingLocked();
    let banner = root.querySelector("#rs-opening-banner");
    if (!locked) {
      if (banner) banner.remove();
      root.querySelectorAll("[data-opening-disabled]").forEach((el) => {
        el.disabled = el.getAttribute("data-opening-disabled") === "1";
        el.removeAttribute("data-opening-disabled");
      });
    } else {
      if (state.page !== "done") {
        if (!banner) {
          banner = document.createElement("div");
          banner.id = "rs-opening-banner";
          banner.className = "rs-banner rs-opening-banner";
          banner.setAttribute("role", "alert");
          root.prepend(banner);
        }
        const html = state.page === "open"
          ? '<div><strong>' + esc(openingMessage(state.boot.opening_status)) + '</strong></div>'
          : openingBanner();
        if (banner._openingHtml !== html) {
          banner.innerHTML = html;
          banner._openingHtml = html;
        }
        banner.querySelectorAll("[data-opening-action]").forEach((b) => {
          b.onclick = (e) => {
            e.preventDefault();
            if (b.dataset.openingAction === "check") { checkOpeningStatus(); return; }
            if ((state.cardWait || state.cardStarting)) {
              showPayNotice("Finish the card payment first.");
              return;
            }
            state.modal = null;
            state.page = "open";
            render();
            loadOpenClose();
          };
        });
      }
      const controls = root.querySelectorAll(
        "#sell-gift-card, .rs-main button, .rs-main input, .rs-main select, .rs-main textarea, " +
        ".rs-pay-screen button, .rs-pay-screen input, .rs-pay-screen select, .rs-pay-screen textarea"
      );
      controls.forEach((el) => {
        if (["discard-header", "back-cart", "go-open"].includes(el.id)) return;
        if (!el.hasAttribute("data-opening-disabled")) {
          el.setAttribute("data-opening-disabled", el.disabled ? "1" : "0");
        }
        el.disabled = true;
      });
      const active = document.activeElement;
      if (active && active.hasAttribute && active.hasAttribute("data-opening-disabled")) active.blur();
    }
    const again = document.getElementById("card-send-again");
    if (again && locked) again.disabled = true;
  }

  function acceptBootOpening(wasLocked) {
    openingGeneration++;
    openingRequest = null;
    if (!state.boot || !state.boot.opening_status) return;
    setOpeningStatus(state.boot.opening_status);
    if (wasLocked && state.boot.opening_status.status === "ok") clearInterruptedSale();
  }

  function resumeOpeningCheck() {
    if (document.visibilityState === "hidden") return;
    const now = Date.now();
    if (now - openingLastFocus < 300) return;
    openingLastFocus = now;
    lockIfOpeningDayChanged();
    checkOpeningStatus();
  }

  if (typeof document !== "undefined" && document.addEventListener) {
    document.addEventListener("visibilitychange", () => {
      if (document.visibilityState === "visible") resumeOpeningCheck();
    });
    window.addEventListener("focus", resumeOpeningCheck);
    window.addEventListener("pageshow", (e) => { if (e.persisted) resumeOpeningCheck(); });
    // Also stop keyboard scanners and events on controls added after rendering.
    ["click", "input", "change", "keydown"].forEach((type) => {
      root.addEventListener(type, (e) => {
        if (!state.boot) return;
        const target = e.target;
        if (!target || !target.closest || !target.closest("#sell-gift-card, .rs-main, .rs-pay-screen")) return;
        if (target.closest("#discard-header, #back-cart, #go-open")) return;
        if (openingCrossedMidnight()) lockIfOpeningDayChanged();
        if (!openingLocked()) return;
        e.preventDefault();
        e.stopImmediatePropagation();
        paintOpeningLock();
      }, true);
    });
  }
  // Opening status: end

  async function boot() {
    const nextBoot = await call("retail_store.pos.register.get_boot", bootArgs());
    const wasOpeningLocked = openingLocked();
    state.boot = nextBoot;
    rememberRegister();
    acceptBootOpening(wasOpeningLocked);
    if (state.boot.taxes_and_charges) state.cart.taxes_and_charges = state.boot.taxes_and_charges;
    await refreshParked();
    await restoreCardDraft();
    const view = new URLSearchParams(location.search).get("view") ||
      (location.pathname.replace(/[/]+$/, "") === "/cash-management" ? "cash" : "");
    if (state.boot.choose_register && view !== "history") {
      // Anything the address asks for, such as a return, follows once a register is chosen.
      state.page = "open";
      render();
      loadOpenClose();
      return;
    }
    await loadReturnSource();
    if (view && ["sell", "open", "history", "cash"].includes(view)) state.page = view;
    else if (!state.boot.shift) state.page = "open";
    render();
    if (state.page === "open") loadOpenClose();
    if (state.page === "history") loadHistory().then(render);
    if (state.page === "cash") loadCash();
  }

  let completeTimer = null;
  let completeLeft = 30;
  let completePaused = false;
  let printWatch = null;
  function stopCompleteCountdown() {
    if (completeTimer) { clearInterval(completeTimer); completeTimer = null; }
    if (printWatch) { clearInterval(printWatch); printWatch = null; }
  }
  function paintCompleteButton() {
    const btn = root.querySelector("#complete-sale");
    if (btn) btn.textContent = "New sale (" + completeLeft + ")";
  }
  function startCompleteCountdown() {
    stopCompleteCountdown();
    completeLeft = 30;
    completePaused = false;
    completeTimer = setInterval(() => {
      if (state.page !== "done") { stopCompleteCountdown(); return; }
      const email = root.querySelector("#receipt-email");
      if (completePaused || (email && document.activeElement === email)) { paintCompleteButton(); return; }
      completeLeft -= 1;
      paintCompleteButton();
      if (completeLeft <= 0) finishCompletedSale();
    }, 1000);
  }
  function finishCompletedSale() {
    stopCompleteCountdown();
    state.completed = null;
    state.returnSource = null;
    state.modal = null;
    state.cart = emptyCart();
    if (state.boot.taxes_and_charges) state.cart.taxes_and_charges = state.boot.taxes_and_charges;
    state.page = "sell";
    state.priced = null;
    state.payAmount = "";
    refreshParked().then(render);
  }
  function openReceipt(doctype, name, gift) {
    const fmt = doctype === "POS Invoice" ? "Retail POS Receipt" : "Retail POS Receipt Sales Invoice";
    const url = "/printview?doctype=" + encodeURIComponent(doctype) + "&name=" + encodeURIComponent(name) + "&format=" + encodeURIComponent(fmt) + "&no_letterhead=1" + (gift ? "&gift=1" : "");
    completePaused = true;
    const win = window.open(url, "_blank");
    if (printWatch) clearInterval(printWatch);
    printWatch = setInterval(() => {
      if (!win || win.closed) {
        completePaused = false;
        clearInterval(printWatch);
        printWatch = null;
      }
    }, 500);
  }
  function completionScreen() {
    const c = state.completed || {};
    const inv = c.invoice || {};
    const p = c.priced || inv;
    const items = p.items || inv.items || [];
    const payments = c.payments || inv.payments || [];
    const discount = saleDiscount(p.discount_amount ? p : inv);
    const subtotal = items.length ? items.reduce((n, i) => n + Number(i.amount || 0), 0) : Number(p.net_total || 0) + discount;
    const rounding = Number(inv.rounding_adjustment || p.rounding_adjustment || 0);
    const total = rounding ? Number(inv.rounded_total || p.rounded_total || p.grand_total || 0) : Number(inv.grand_total || p.grand_total || 0);
    return '<div class="rs-pay-screen rs-done-screen">' +
      '<section class="rs-pay-left">' +
        items.map((i) => '<div class="rs-total-row"><span>' + esc(i.qty) + ' &nbsp; ' + esc(i.item_name) + lineDiscountTag(i) + giftCardTag(i) + '</span><span>' + lineAmount(i) + '</span></div>').join("") +
        '<div class="rs-total-row"><span>Subtotal</span><span>' + money(subtotal) + '</span></div>' +
        (discount ? '<div class="rs-total-row rs-discount-row"><span>' + esc(c.title || "Discount") + '</span><span>−' + money(discount) + '</span></div>' : '') +
        ((p.taxes || inv.taxes || []).map((t) => '<div class="rs-total-row"><span>' + esc(taxLabel(t)) + '</span><span>' + money(t.tax_amount) + '</span></div>').join("")) +
        '<div class="rs-total-row rs-grand-total"><span>Total</span><span>' + money(inv.grand_total || p.grand_total) + '</span></div>' +
        savingsLine({ items: items, discount_amount: discount }) +
        payments.map((pay) => '<div class="rs-total-row"><span>' + esc(pay.mode_of_payment) + '</span><span>' + money(pay.amount) + '</span></div>').join("") +
        (rounding ? '<div class="rs-total-row"><span>Cash rounding</span><span>' + (rounding > 0 ? "+" : "−") + money(Math.abs(rounding)) + '</span></div>' : '') +
        (c.exchange ? '<div class="rs-total-row"><span>Returned items (' + esc(c.exchange.return_invoice) + ')</span><span>−' + money(c.exchange.credit) + '</span></div>' : '') +
        (c.exchange && c.exchange.refund ? '<div class="rs-total-row"><span>Refunded, ' + esc(c.exchange.refund.mode_of_payment) + '</span><span>' + money(c.exchange.refund.amount) + '</span></div>' : '') +
        (Number(c.change || inv.change || 0) ? '<div class="rs-total-row"><span>Change due</span><span>' + money(c.change || inv.change) + '</span></div>' : '') +
      '</section>' +
      '<section class="rs-pay-right rs-done-card">' +
        '<div class="rs-done-check" aria-hidden="true">✓</div>' +
        '<h1>' + (c.exchange ? (c.exchange.return_invoice === inv.name ? "Return completed" : "Exchange completed") : "Sale completed") + '</h1>' +
        (c.exchange && c.exchange.refund ? '<p class="rs-done-change">Give back ' + money(c.exchange.refund.amount) + ' · ' + esc(c.exchange.refund.mode_of_payment) + '</p>' : '') +
        (Number(c.change || 0) ? '<p class="rs-done-change">Change due ' + money(c.change) + '</p>' : '') +
        (inv.posting_date ? '<p class="rs-done-time">' + esc(formatInvoiceTime(inv)) + '</p>' : '') +
        '<div class="rs-done-receipts"><button class="rs-btn" id="print-receipt">Print receipt</button><button class="rs-btn" id="gift-receipt">Gift receipt</button></div>' +
        '<label for="receipt-email">Email the receipt</label>' +
        '<div class="rs-done-email"><input id="receipt-email" type="email" placeholder="Customer email" value="' + esc(c.email || "") + '"><button class="rs-btn" id="email-receipt">Send</button></div>' +
        '<button class="rs-btn primary rs-complete" id="complete-sale">New sale (30)</button>' +
      '</section></div>';
  }
  function bindCompletion() {
    const c = state.completed || {};
    const inv = c.invoice || {};
    const printBtn = root.querySelector("#print-receipt");
    if (printBtn) printBtn.onclick = () => openReceipt(inv.doctype || "Sales Invoice", inv.name, false);
    const giftBtn = root.querySelector("#gift-receipt");
    if (giftBtn) giftBtn.onclick = () => openReceipt(inv.doctype || "Sales Invoice", inv.name, true);
    const done = root.querySelector("#complete-sale");
    if (done) done.onclick = () => finishCompletedSale();
    const email = root.querySelector("#receipt-email");
    if (email) {
      email.onfocus = () => { completePaused = true; };
      email.onblur = () => { completePaused = false; };
      email.oninput = () => { completePaused = true; };
    }
    const send = root.querySelector("#email-receipt");
    if (send) send.onclick = async () => {
      try {
        const value = (root.querySelector("#receipt-email").value || "").trim();
        const res = await call("retail_store.pos.register.email_receipt", { invoice: inv.name, email: value });
        rsAlert("Receipt sent to " + res.email);
      } catch (e) { rsAlert(e.message); }
    };
    paintCompleteButton();
  }


  function setPageInert(on) {
    const nodes = [document.querySelector(".sidebar-column"), document.querySelector(".navbar"), document.querySelector("header"), root];
    nodes.forEach((node) => {
      if (!node) return;
      if (on) node.setAttribute("inert", "");
      else node.removeAttribute("inert");
    });
    document.body.classList.toggle("rs-card-locked", !!on);
  }

  document.addEventListener("keydown", (event) => {
    if (event.key !== "Tab" || !state.cardWait) return;
    const host = document.getElementById("rs-card-modal");
    if (!host) return;
    const buttons = Array.from(host.querySelectorAll("button:not([disabled])"));
    if (!buttons.length) { event.preventDefault(); return; }
    const index = buttons.indexOf(document.activeElement);
    event.preventDefault();
    const next = event.shiftKey ? (index <= 0 ? buttons.length - 1 : index - 1) : (index === buttons.length - 1 ? 0 : index + 1);
    buttons[next].focus();
  }, true);

  function paintCardModal() {
    let host = document.getElementById("rs-card-modal");
    if (!state.cardWait) {
      if (host) host.remove();
      setPageInert(false);
      return;
    }
    if (!host) {
      host = document.createElement("div");
      host.id = "rs-card-modal";
      document.body.appendChild(host);
    }
    const waiting = state.cardWait;
    const resending = !!waiting.resending;
    const cancelling = !!waiting.cancelling;
    const busy = resending || cancelling;
    const timedOut = !!waiting.timedOut && !resending;
    const title = timedOut ? "Card timed out" : "Waiting for card";
    const dots = '<div class="rs-card-dots" aria-hidden="true"><span></span><span></span><span></span></div>';
    const invoice = state.cart.name || "";
    const amount = waiting.amount != null ? waiting.amount : (state.priced && (state.priced.remaining || state.priced.grand_total));
    const sale = invoice ? '<p class="rs-card-sale"><strong>' + esc(invoice) + '</strong>' + (amount != null ? ' · ' + esc(money(amount)) : '') + '</p>' : '';
    const disabled = busy ? " disabled" : "";
    const html = '<div class="rs-card-backdrop" role="dialog" aria-modal="true" aria-label="' + title + '" aria-busy="' + (busy ? "true" : "false") + '">' +
      '<div class="rs-card-popup">' +
      '<h2>' + title + '</h2>' + sale +
      (resending ? '<p>Checking the previous attempt and sending the payment again…</p>' : '') +
      (cancelling ? '<p>Checking Helcim and cancelling…</p>' : '') +
      (timedOut ? '<p>The card was not approved. You can send the same payment again, or cancel and choose another tender.</p>' : dots) +
      (waiting.error ? '<p class="rs-error" role="alert">' + esc(waiting.error) + '</p>' : '') +
      '<p class="rs-card-reader-note">Cancelling closes this payment on the register. The reader may still show the amount until it times out.</p>' +
      '<div class="rs-card-actions">' +
      (timedOut ? '<button type="button" class="rs-btn primary" id="card-send-again"' + disabled + '>Send again</button>' : '') +
      '<button type="button" class="rs-btn" id="card-cancel"' + disabled + '>Cancel</button>' +
      (timedOut ? '<button type="button" class="rs-btn" id="card-history"' + disabled + '>Keep sale and open Sales history</button>' : '') +
      '</div></div></div>';
    if (host._cardHtml !== html) {
      host.innerHTML = html;
      host._cardHtml = html;
    }
    setPageInert(true);
    const cancel = host.querySelector("#card-cancel");
    if (cancel) cancel.onclick = () => cancelCardFromModal();
    const again = host.querySelector("#card-send-again");
    if (again) again.onclick = () => sendCardAgain();
    const history = host.querySelector("#card-history");
    if (history) history.onclick = () => leaveCardForHistory();
    const focus = again || cancel;
    if (!busy && focus && !host.contains(document.activeElement)) focus.focus();
  }

  async function leaveCardForHistory() {
    const waiting = state.cardWait;
    if (!waiting || !waiting.timedOut || waiting.checking) return;
    stopCardPoll();
    state.cardWait = null;
    state.cart = emptyCart();
    if (state.boot.taxes_and_charges) state.cart.taxes_and_charges = state.boot.taxes_and_charges;
    state.priced = null;
    state.modal = null;
    state.payAmount = "";
    state.page = "history";
    render();
    try {
      await refreshParked();
      await loadHistory();
    } catch (e) { rsAlert(e.message); }
    render();
  }

  function render() {
    const held = holdFocus();
    drawRegister();
    settleFocus(held);
    showEmptySale();
  }
  // Every change redraws the page, so the field being used and its text are put back.
  let shownModal = null;
  const finePointer = () => !window.matchMedia || window.matchMedia("(pointer: fine)").matches;
  function holdFocus() {
    const el = document.activeElement;
    if (!el || !root.contains(el) || !el.matches("input:not([type=checkbox]), textarea, select")) return null;
    const mark = el.id ? "#" + CSS.escape(el.id) : Array.from(el.attributes)
      .filter((a) => a.name.startsWith("data-")).map((a) => "[" + a.name + '="' + CSS.escape(a.value) + '"]').join("");
    return mark ? { mark, page: state.page, modal: shownModal, search: el.id === "search", value: el.value, start: el.selectionStart } : null;
  }
  function settleFocus(held) {
    const opened = state.modal && state.modal !== shownModal;
    shownModal = state.modal;
    if (!state.boot || !["sell", "pay"].includes(state.page) || state.cardWait || document.querySelector("#rs-dialog-host .rs-modal")) return;
    if (!opened && held && held.page === state.page && held.modal === state.modal) {
      const el = root.querySelector(held.mark);
      if (el && !el.disabled) {
        if (held.search || state.modal) el.value = held.value;
        el.focus({ preventScroll: true });
        if (held.search && held.start != null) el.setSelectionRange(held.start, held.start);
        if (held.search && held.value.trim()) typeSearch();
        return;
      }
    }
    // Ready for typing or the next scan. On a touch screen this would open the keyboard.
    const active = document.activeElement;
    if (!finePointer() || (active && active !== document.body)) return;
    if (state.modal) {
      const first = root.querySelector(".rs-modal :is(input, textarea):not([type=hidden])");
      if (first) first.focus();
      return;
    }
    const search = root.querySelector("#search");
    if (state.page === "sell" && search && !search.disabled) {
      search.focus({ preventScroll: true });
    }
  }
  function drawRegister() {
    syncRegisterMenu();
    if (!state.boot) { root.innerHTML = "<p style='padding:24px'>Loading register…</p>"; return; }
    if (state.boot.choose_register && !["open", "history", "cash"].includes(state.page)) {
      state.page = "open";
      setTimeout(loadOpenClose);
    }
    if (state.page === "pay") { root.innerHTML = payScreen(); bind(); formatMoneyInputs(); paintCardModal(); paintOpeningLock(); return; }
    if (state.page === "done") {
      root.innerHTML = '<div class="rs-register-head">' + (state.boot.pos_profile ? '<p class="rs-profile-sub">' + esc(state.boot.pos_profile) + '</p>' : '') + '<span class="rs-status-badge ' + (state.boot.shift ? 'open' : 'closed') + '">' + (state.boot.shift ? 'Open' : 'Closed') + '</span></div>' + completionScreen();
      addReprintButton(root.querySelector(":scope > .rs-register-head"));
      bindCompletion();
      paintCardModal(); paintOpeningLock();
      return;
    }
    const profile = state.boot.pos_profile ? ('<p class="rs-profile-sub">' + esc(state.boot.pos_profile) + '</p>') : '';
    const badge = state.boot.choose_register ? '' : '<span class="rs-status-badge ' + (state.boot.shift ? 'open' : 'closed') + '">' + (state.boot.shift ? 'Open' : 'Closed') + '</span>';
    root.innerHTML = '<div class="rs-register-head">' + profile + badge + '</div>' + `
      ${state.page === "sell" ? sellView() : `<section class="rs-page">${pageView()}</section>`}
      ${state.modal ? modalView() : ""}`;
    const registerHead = root.querySelector(":scope > .rs-register-head");
    if (registerHead && state.page === "sell" && state.boot.can_manage_cash && state.boot.shift) {
      const cashButton = document.createElement("button");
      cashButton.type = "button";
      cashButton.className = "rs-link";
      cashButton.id = "go-cash-management";
      cashButton.textContent = "Cash management";
      cashButton.onclick = openCashManagementFromRegister;
      registerHead.appendChild(cashButton);
    }
    if (registerHead && state.boot.can_change_register && state.page !== "pay") {
      const change = document.createElement("button");
      change.type = "button";
      change.className = "rs-link";
      change.id = "change-register";
      change.textContent = "Change register";
      change.onclick = changeRegister;
      registerHead.appendChild(change);
    }
    addReprintButton(registerHead);
    if (registerHead && state.page === "sell" && state.boot.sells_gift_cards) {
      const giftCard = document.createElement("button");
      giftCard.type = "button";
      giftCard.className = "rs-btn primary";
      giftCard.id = "sell-gift-card";
      giftCard.textContent = "Sell gift card";
      giftCard.disabled = !registerIsOpen();
      registerHead.appendChild(giftCard);
    }
    const page = root.querySelector(":scope > .rs-page");
    const title = page && page.querySelector(":scope > h1");
    if (page && state.page === "cash") page.classList.add("rs-cash-page");
    if (title) {
      const head = document.createElement("div");
      head.className = "rs-page-head";
      title.before(head);
      head.appendChild(title);
      const info = root.querySelector(":scope > .rs-register-head");
      if (info) head.appendChild(info);
    }
    bind();
    formatMoneyInputs();
    paintCardModal(); paintOpeningLock();
  }

  function registerIsOpen() {
    return !!(state.boot && state.boot.shift);
  }


  const roundMoney = (v) => Math.round((Number(v) || 0) * 100) / 100;
  const percentText = (v) => String(Math.round((Number(v) || 0) * 100) / 100);
  // The store's stock is only a warning. The sale goes through, see pos/stock.py.
  function rememberStock(rows) {
    (rows || []).forEach((row) => { if (row.stock_left !== undefined) state.stock[row.item_code] = row.stock_left; });
  }
  function stockWarning(item) {
    const left = state.stock[item.item_code];
    if (left == null) return "";
    const same = (i) => i.item_code === item.item_code;
    const free = ((state.priced && state.priced.items) || []).filter((i) => same(i) && i.is_free_item);
    const needed = state.cart.items.filter(same).concat(free).reduce((n, i) => n + Number(i.qty || 0), 0);
    if (needed <= left) return "";
    return '<span class="rs-stock-warning">' + (left > 0 ? "Only " + percentText(left) : "None") + " left</span>";
  }
  function cartLineValues(item) {
    const list = !item.open_price && Number(item.price_list_rate) ? Number(item.price_list_rate) : Number(item.rate || 0);
    const base = list;
    const perUnit = item.line_discount_type === "$" ? Number(item.discount_amount || 0) :
      roundMoney(base * (Number(item.discount_percentage) || 0) / 100);
    const rate = roundMoney(base - perUnit);
    return {
      item_code: item.item_code, qty: Number(item.qty) || 0, price_list_rate: base,
      rate: rate, discount_amount: perUnit,
      discount_percentage: item.line_discount_type === "$" ? 0 : (Number(item.discount_percentage) || 0),
      amount: roundMoney(rate * (Number(item.qty) || 0))
    };
  }
  function lineDiscountInfo(i) {
    const qty = Number(i.qty) || 0;
    const rate = Number(i.rate) || 0;
    const base = Number(i.price_list_rate) || rate + (Number(i.discount_amount) || 0);
    const perUnit = base > rate ? roundMoney(base - rate) : 0;
    if (qty <= 0 || perUnit <= 0) return null;
    return {
      original: roundMoney(base * qty), amount: roundMoney(perUnit * qty), perUnit: perUnit,
      percent: Number(i.discount_percentage) || (base ? perUnit / base * 100 : 0),
      fixed: !Number(i.discount_percentage)
    };
  }
  function lineDiscountTag(i) {
    const d = lineDiscountInfo(i);
    if (!d) return "";
    const each = Number(i.qty) !== 1 ? " each" : "";
    const tag = d.fixed ? "−" + money(d.perUnit) + each :
      "−" + percentText(d.percent) + "% / −" + money(d.perUnit) + each;
    return '<span class="rs-line-discount">' + esc((i.promotion_title ? i.promotion_title + " · " : "") + tag) + "</span>";
  }
  function giftCardTag(i) {
    return i.gift_card ? '<small class="rs-gift-number">Number ' + esc(i.gift_card) + "</small>" : "";
  }
  function lineAmount(i) {
    const d = lineDiscountInfo(i);
    const amount = money(i.amount != null ? i.amount : Number(i.rate) * Number(i.qty));
    if (!d) return amount;
    return '<span class="rs-line-amount"><s class="rs-original-price">' + money(d.original) + "</s><span>" + amount + "</span></span>";
  }
  function savingsLine(p) {
    const lines = ((p && p.items) || []).reduce((sum, i) => {
      const d = lineDiscountInfo(i);
      return sum + (d ? d.amount : 0);
    }, 0);
    if (lines <= 0) return "";
    const total = roundMoney(lines + saleDiscount(p));
    return '<div class="rs-total-row rs-savings"><span>Total savings</span><span>' + money(total) + "</span></div>";
  }
  function displayedCartLine(item, idx) {
    const priced = state.priced && state.priced.items && state.priced.items[idx];
    if (priced && priced.item_code === item.item_code && Number(priced.qty) === Number(item.qty)) return priced;
    return cartLineValues(item);
  }
  function isOpenPrice(item) {
    return item.open_price === true || (item.open_price == null && !item.price_list_rate && Number(item.rate || 0) === 0);
  }
  function lineDetail(item, idx) {
    const current = cartLineValues(item);
    const open = isOpenPrice(item);
    const kind = item.line_discount_type === "$" ? "$" : "%";
    const priceValue = open ? Number(item.rate || 0) : current.rate;
    const discount = kind === "$" ? Number(item.discount_amount || 0) : Number(item.discount_percentage || 0);
    const shown = displayedCartLine(item, idx);
    return '<div class="rs-line-edit">' +
      '<label class="rs-line-field"><span>' + (open ? "Price ($)" : "Unit price ($)") + "</span>" +
      '<input type="number" min="0.01" step="0.01" inputmode="decimal" data-line-price="' + idx + '" value="' +
      esc(priceValue > 0 ? priceValue.toFixed(2) : "") + '" placeholder="Enter price"></label>' +
      '<div class="rs-line-field"><label for="line-discount-' + idx + '">Discount' +
      (kind === "$" ? " (per unit)" : "") + "</label>" +
      '<div class="rs-line-discount-control"><div class="rs-seg">' +
      '<button type="button" data-line-type="%" data-line-index="' + idx + '" class="' + (kind === "%" ? "active" : "") + '" aria-pressed="' + (kind === "%") + '">%</button>' +
      '<button type="button" data-line-type="$" data-line-index="' + idx + '" class="' + (kind === "$" ? "active" : "") + '" aria-pressed="' + (kind === "$") + '">$</button>' +
      '</div><input id="line-discount-' + idx + '" type="number" min="0" step="0.01" inputmode="decimal" data-line-discount="' + idx + '" value="' +
      esc(percentText(discount)) + '"></div></div></div>' +
      '<p class="rs-line-help">' +
      (!open && Number(item.price_list_rate) ? "List price " + money(item.price_list_rate) + " · " : "") +
      "Unit price after discount " + money(shown.rate) +
      ". Max discount for your role: " + (state.boot.discount_limit == null ? "no limit" : esc(state.boot.discount_limit) + "%") + ".</p>";
  }


  function estimatedManualDiscount() {
    // Highest manual discount on any one line, measured from the price after promotions.
    let worst = 0;
    const pricedItems = (state.priced && state.priced.items) || [];
    const promoHoldsAdditional = Boolean(state.cart.pricing_rule && !state.cart.coupon_code);
    const salePct = promoHoldsAdditional
      ? (Number(state.cart.manual_sale_discount_percentage) || 0)
      : (Number(state.cart.additional_discount_percentage) || 0);
    const saleAmt = promoHoldsAdditional
      ? (Number(state.cart.manual_sale_discount_amount) || 0)
      : (Number(state.cart.discount_amount) || 0);
    let saleBase = 0;
    for (const item of state.cart.items || []) {
      const qty = Number(item.qty) || 0;
      if (qty <= 0) continue;
      saleBase += cartLineValues(item).rate * qty;
    }
    (state.cart.items || []).forEach((item, idx) => {
      const qty = Number(item.qty) || 0;
      if (qty <= 0 || item.is_free_item) return;
      const v = cartLineValues(item);
      const list = Number(v.price_list_rate) || 0;
      if (list <= 0) return;
      const priced = pricedItems[idx] || {};
      let afterPromo = list;
      if (!item.line_edited && priced.pricing_rules && Number(priced.rate) > 0) afterPromo = Number(priced.rate);
      let finalNet = item.line_edited ? Number(v.rate) : afterPromo;
      if (item.line_edited && priced.pricing_rules && Number(priced.rate) > 0 && Number(priced.rate) + 0.001 < Number(v.rate)) {
        afterPromo = Number(priced.rate);
        finalNet = Number(priced.rate);
      }
      if (salePct) finalNet *= 1 - salePct / 100;
      else if (saleAmt && saleBase) finalNet *= Math.max(0, 1 - saleAmt / saleBase);
      const pct = afterPromo ? (afterPromo - finalNet) / afterPromo * 100 : 0;
      if (pct > worst) worst = pct;
    });
    return worst;
  }

  function estimatedCartDiscount() {
    let base = 0, final = 0;
    for (const item of state.cart.items || []) {
      const qty = Number(item.qty) || 0;
      if (qty <= 0) continue;
      const v = cartLineValues(item);
      base += v.price_list_rate * qty;
      final += v.rate * qty;
    }
    const pct = Number(state.cart.additional_discount_percentage) || 0;
    if (pct) final *= 1 - pct / 100;
    else final -= Number(state.cart.discount_amount) || 0;
    return base ? (base - final) / base * 100 : 0;
  }

  async function editCartLine(idx, field, raw, newType) {
    const cart = state.cart;
    const item = cart.items[idx];
    if (!item) return;
    if (state.boot && state.boot.opening_status) {
      if (!(await ensureOpeningCurrent())) return;
      if (state.cart !== cart || cart.items[idx] !== item) return;
    }
    const original = JSON.parse(JSON.stringify(item));
    const previousPrice = state.priced;
    try {
      const value = raw === "" ? 0 : Number(raw);
      if (!Number.isFinite(value) || value < 0) throw new Error("Enter a valid amount of 0 or more.");
      const open = isOpenPrice(item);
      if (!open && !Number(item.price_list_rate)) item.price_list_rate = Number(item.rate) || 0;
      const list = open ? Number(item.rate || 0) : Number(item.price_list_rate || item.rate || 0);
      if (field === "price") {
        if (value <= 0) throw new Error("Price must be greater than 0 for " + (item.item_name || item.item_code) + ".");
        if (open) {
          item.rate = roundMoney(value);
          item.price_list_rate = item.rate;
        } else {
          if (value > list + 0.001) throw new Error("Price cannot be higher than the list price of " + money(list) + ".");
          const reduction = roundMoney(list - value);
          item.rate = list;
          if (item.line_discount_type === "$") {
            item.discount_amount = reduction;
            item.discount_percentage = 0;
          } else {
            item.line_discount_type = "%";
            item.discount_percentage = list ? reduction / list * 100 : 0;
            item.discount_amount = 0;
          }
        }
      } else if (field === "discount" || field === "type") {
        const oldType = item.line_discount_type === "$" ? "$" : "%";
        let pct = oldType === "%" ? value : (list ? value / list * 100 : 0);
        let amount = oldType === "$" ? value : list * value / 100;
        if (oldType === "$" && !list && value > 0) throw new Error("Enter the item price before applying a dollar discount.");
        if (pct > 100 || (list && amount > list + 0.001)) throw new Error("Discount cannot exceed the item price.");
        const type = field === "type" ? newType : oldType;
        item.line_discount_type = type;
        if (type === "$") {
          item.discount_amount = roundMoney(amount);
          item.discount_percentage = 0;
        } else {
          item.discount_percentage = Math.round(pct * 10000) / 10000;
          item.discount_amount = 0;
        }
      }
      if (item.line_discount_type === "$" && Number(item.discount_amount) > (Number(item.rate) || 0)) {
        throw new Error("Discount cannot exceed the item price.");
      }
      item.line_edited = 1;
      const before = cartLineValues(original);
      const after = cartLineValues(item);
      if (after.discount_amount > 0) {
        if (after.discount_amount !== before.discount_amount || after.price_list_rate !== before.price_list_rate || !item.line_discount_applied_by) {
          item.line_discount_applied_by = state.boot.user || null;
        }
      } else {
        delete item.line_discount_applied_by;
      }
      const limit = state.boot.discount_limit;
      if (field !== "type" && limit != null && estimatedManualDiscount() > Number(limit) + 0.01) {
        throw new Error(discountLimitMessage(limit));
      }
      await price();
    } catch (e) {
      if (state.cart === cart) {
        const index = cart.items.indexOf(item);
        if (index >= 0) cart.items[index] = original;
        state.priced = previousPrice;
        render();
        rsAlert(e.message);
      }
    }
  }
  function discountLimitMessage(limit) {
    const message = "Max discount for your role is " + limit + "%.";
    return state.boot && state.boot.discount_manager_override === false
      ? message
      : message + " A manager is needed for a larger discount.";
  }
  function zeroPriceLine() {
    return (state.cart.items || []).findIndex((item, idx) => {
      if (Number(item.qty) < 0) return false;
      if (isOpenPrice(item) && Number(item.rate || 0) <= 0) return true;
      return Number(displayedCartLine(item, idx).rate || 0) <= 0;
    });
  }
  function extraZeroPrice() {
    return ((state.priced && state.priced.items) || []).find(
      (i) => !Number(i.is_free_item) && Number(i.qty) >= 0 && Number(i.rate || 0) <= 0
    );
  }
  function hasZeroPrice() {
    return zeroPriceLine() >= 0 || !!extraZeroPrice();
  }
  function checkOpenPrices() {
    const idx = zeroPriceLine();
    const missing = idx >= 0 ? state.cart.items[idx] : extraZeroPrice();
    if (!missing) return true;
    state.page = "sell";
    if (idx >= 0) state.cart.expanded = idx;
    render();
    const input = idx >= 0 ? root.querySelector('[data-line-price="' + idx + '"]') : null;
    if (input) input.focus();
    rsAlert("Enter a price greater than 0 for " + (missing.item_name || missing.item_code) + " before taking payment.");
    return false;
  }

  function saleDiscount(p) {
    if (!p) return 0;
    return Number((p.display_discount_amount != null ? p.display_discount_amount : p.discount_amount) || 0);
  }
  function preDiscountSubtotal(p) {
    const items = (p && p.items) || [];
    if (items.length) return items.reduce((n, i) => n + Number(i.amount || 0), 0);
    return Number((p && p.net_total) || 0) + saleDiscount(p);
  }
  // One row for each discount the cashier put on the sale. With removable, each can be taken off.
  function discountLine(p, removable) {
    const amount = saleDiscount(p), c = state.cart, rows = [];
    const typed = typedDiscount(), hasTyped = Number(typed.value) > 0;
    const row = (title, value, which) => rows.push('<div class="rs-total-row rs-discount-row"><span>' + esc(title) +
      '</span>' + (removable && which ? '<button type="button" class="rs-link rs-discount-trash" data-discount-off="' + which +
        '" title="Remove discount" aria-label="Remove ' + esc(title) + '">' + icon("remove") + '</button>' : "") +
      '<span>' + (value ? "−" + money(value) : "on the products") + '</span></div>');
    // The invoice has room for one discount on the whole sale. The other one is in the prices of the products.
    const picked = c.pricing_rule || c.coupon_code;
    const typedOnProducts = !!(p && p.typed_on_products);
    if (picked) {
      row(c.pricing_rule_title || (c.coupon_code ? c.coupon_code + " discount" : "Discount"),
        hasTyped && !typedOnProducts ? 0 : amount, "picked");
    }
    if (hasTyped) {
      row(picked ? "Your discount of " + (typed.kind === "$" ? money(typed.value) : percentText(typed.value) + "%") : "Discount",
        typedOnProducts ? 0 : amount, "typed");
    }
    if (!rows.length && amount) row("Discount", amount);
    return rows.join("");
  }
  function cashRoundingLine(p) {
    const adj = Number((p && p.rounding_adjustment) || 0);
    if (!adj) return "";
    return '<div class="rs-total-row"><span>Cash rounding</span><span>' + (adj > 0 ? "+" : "−") + money(Math.abs(adj)) + '</span></div>';
  }
  function receiptUrl(name, gift) {
    const dt = (state.completed && state.completed.doctype) || "Sales Invoice";
    const fmt = dt === "POS Invoice" ? "Retail POS Receipt" : "Retail POS Receipt Sales Invoice";
    return "/printview?doctype=" + encodeURIComponent(dt) + "&name=" + encodeURIComponent(name) + "&format=" + encodeURIComponent(fmt) + "&no_letterhead=1" + (gift ? "&gift=1" : "");
  }

  function returnedQty(row) {
    const line = returnLines().find((i) => i.row === row);
    return line ? Number(line.qty) : 0;
  }
  function returnAmount(line) {
    const rows = (state.priced && state.priced.exchange && state.priced.exchange.items) || [];
    const row = rows.find((i) => i.row === line.row && Math.abs(Number(i.qty)) === Number(line.qty));
    return money(row ? row.amount : -Number(line.rate) * Number(line.qty));
  }
  function exchangeOf(p) {
    return hasReturn() ? (p && p.exchange) || null : null;
  }
  function exchangeLines(p) {
    const ex = exchangeOf(p);
    if (!ex) return "";
    return '<div class="rs-total-row"><span>Returned items, with tax</span><span>−' + money(ex.credit) + '</span></div>' +
      (Number(ex.refund) ? '<div class="rs-total-row"><strong>To refund</strong><strong>' + money(ex.refund) + '</strong></div>' : '');
  }
  function payButton(p) {
    const ex = exchangeOf(p);
    if (ex && Number(ex.refund)) return { label: "Refund", amount: ex.refund };
    const count = itemCount();
    if (ex) return { label: Number(p.remaining) ? "Pay the difference" : "Finish exchange", amount: p.remaining };
    return { label: "Pay " + count + " item" + (count === 1 ? "" : "s"), amount: p.remaining != null ? p.remaining : p.grand_total };
  }

  const ICONS = {
    search: '<circle cx="11" cy="11" r="7"/><path d="M20 20l-3.5-3.5"/>',
    customer: '<circle cx="12" cy="8" r="4"/><path d="M4 20c1.5-4 14.5-4 16 0"/>',
    remove: '<path d="M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13M10 11v5M14 11v5"/>',
  };
  const icon = (name) => '<svg class="rs-ico" viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="2">' + ICONS[name] + "</svg>";
  function customerBox() {
    const picked = state.cart.customer && state.cart.customer !== state.boot.customer;
    const fixed = state.cart.exchange || (state.cart.payments || []).length;
    return `<div class="customer">
      <div class="rs-customer-label"><label for="customer">Customer</label>${picked && !fixed ? '<button type="button" class="rs-link" id="customer-remove">Remove</button>' : ""}</div>
      <div class="rs-customer-field">
        <input id="customer" placeholder="Name, phone or email (optional)" title="Shortcut F4" autocomplete="off" value="${esc(state.cart.customer_name || "")}">
        ${icon("customer")}
        <div id="cust-results"></div>
      </div>
    </div>`;
  }
  function saleLine(i, idx) {
    const shown = displayedCartLine(i, idx);
    const open = state.cart.expanded === idx;
    const name = esc(i.item_name || i.item_code);
    const each = Number(i.qty) !== 1 ? `<small class="rs-line-each">${money(shown.rate)} each</small>` : "";
    const note = i.note && !open ? `<small class="rs-line-each">Note: ${esc(i.note)}</small>` : "";
    return `<div class="rs-line${open ? " open" : ""}">
      ${picture(i.image)}<span class="rs-line-name">${name}<small class="rs-line-sku">${esc(i.item_code)}</small>${each}${lineDiscountTag(shown)}${lineDiscountInfo(cartLineValues(i)) && !shown.promotion_title ?
        ` <button type="button" class="rs-link rs-discount-off" data-line-discount-off="${idx}" aria-label="Remove the discount from ${name}">Remove</button>` : ""}${giftCardTag(i)}${note}${stockWarning(i)}</span>
      ${i.gift_card ? `<span class="rs-line-qty">${esc(i.qty)}</span>` : `<span class="rs-line-qty">
        <button type="button" class="rs-btn" data-qty="${idx}" data-step="-1" aria-label="One less ${name}" ${Number(i.qty) <= 1 ? "disabled" : ""}>−</button>
        <input data-qty-input="${idx}" type="number" min="1" inputmode="numeric" aria-label="Quantity of ${name}" value="${esc(i.qty)}">
        <button type="button" class="rs-btn" data-qty="${idx}" data-step="1" aria-label="One more ${name}">+</button>
      </span>`}
      <span class="rs-line-total">${lineAmount(shown)}</span>
      <button type="button" class="rs-link rs-line-edit-toggle" data-expand-line="${idx}" aria-expanded="${open}" aria-label="${open ? "Close" : "Edit"} ${name}">${open ? "Close" : "Edit"}</button>
      <button type="button" class="rs-link rs-line-remove" data-del="${idx}" title="Remove" aria-label="Remove ${name}">${icon("remove")}</button>
      ${open && i.gift_card ? `<div class="rs-line-detail"><p class="rs-line-help">To change the number or the amount, remove this line and add the gift card again.</p></div>` : open ? `<div class="rs-line-detail">
        ${lineDetail(i, idx)}
        <label class="rs-line-field rs-line-note"><span>Note</span><input data-line-note="${idx}" placeholder="Enter a note" value="${esc(i.note || "")}"></label>
      </div>` : ""}
    </div>`;
  }
  function sellView() {
    const p = state.priced || {};
    const parkedCount = state.parked.length;
    const closed = !registerIsOpen() || openingLocked();
    return `
      <div class="rs-main">
        <section class="rs-sell">
          <div class="rs-sale-bar">
            <div class="rs-search">
              ${icon("search")}
              <input id="search" placeholder="Scan or search for a product" title="Shortcut F2" aria-label="Scan or search for a product" autocomplete="off" ${closed ? "disabled" : ""}>
              <div id="results" class="rs-results" hidden></div>
            </div>
            <div class="actions">
              ${parkedCount ? `<button class="rs-link" id="retrieve">Retrieve sale (${parkedCount})</button>` : ""}
              <button class="rs-link" id="park" ${cartEmpty() ? "disabled" : ""}>Park sale</button>
              <button class="rs-link" id="discard-header" ${cartEmpty() ? "disabled" : ""}>Discard sale</button>
            </div>
          </div>
          ${closed && !openingLocked() ? `<div class="rs-banner">Open the register before selling. <button class="rs-btn primary" id="go-open">Open register</button></div>` : ""}
          <div class="rs-tiles">
            ${(state.boot.quick_tiles || []).map((t) => `<button class="rs-tile" data-item="${esc(t.item)}">${esc(t.label)}</button>`).join("")}
          </div>
          ${state.returnSource ? `<div class="rs-banner rs-return-source"><strong>Return or exchange for ${esc(state.returnSource.name)}</strong>
            <p>Choose what comes back. Add new items to the sale to exchange them.</p>
            <div>${(state.returnSource.items || []).map((i) => `<button class="rs-btn" data-return-item="${esc(i.row)}" ${i.returnable_qty > returnedQty(i.row) ? "" : "disabled"}>Return ${esc(i.item_name)}${i.gift_card ? " " + esc(i.gift_card) : ""} (${esc(roundMoney(i.returnable_qty - returnedQty(i.row)))} left)</button>`).join(" ")}</div></div>` : ""}
          <div class="rs-lines">
            ${returnLines().map((i) => `<div class="rs-line rs-return-line">
              ${picture(i.image)}<span class="rs-line-name">${esc(i.item_name)}${i.item_code ? `<small class="rs-line-sku">${esc(i.item_code)}</small>` : ""}<small>Return</small></span>
              <span class="rs-line-qty">−${esc(i.qty)}</span><span class="rs-line-total">${returnAmount(i)}</span><span></span>
              <button type="button" class="rs-link rs-line-remove" data-return-del="${esc(i.row)}" title="Don't return" aria-label="Don't return ${esc(i.item_name)}">${icon("remove")}</button>
            </div>`).join("")}
            ${state.cart.items.map(saleLine).join("")}
            ${cartEmpty() && !closed ? '<p class="rs-sale-empty">Scan a product or search for it to start the sale.</p>' : ""}
          </div>
        </section>
        <aside class="rs-cart">
          ${customerBox()}
          <div class="rs-add">
            <button type="button" class="rs-btn" id="discount">Discount</button>
            <button type="button" class="rs-btn" id="promo">Promo code</button>
            <button type="button" class="rs-btn" id="note-toggle" aria-expanded="${!!(state.noteOpen || state.cart.remarks)}">Note</button>
          </div>
          ${state.noteOpen || state.cart.remarks ? `<div class="rs-note">
            <label for="sale-note">Note on the receipt</label>
            <textarea id="sale-note" rows="2" placeholder="The customer sees this on their receipt">${esc(state.cart.remarks || "")}</textarea>
          </div>` : ""}
          <div class="rs-footer">
            <div class="rs-notice-slot" data-register-notice></div>
            <div class="rs-total-row"><span>Subtotal</span><span>${money(p.discount_amount ? preDiscountSubtotal(p) : (p.net_total || 0))}</span></div>
            ${discountLine(p, true)}
            ${(p.taxes || []).map((t) => `<div class="rs-total-row"><span>${esc(taxLabel(t))}</span><span>${money(t.tax_amount)}</span></div>`).join("") || `<div class="rs-total-row"><span>Tax</span><span>${money(0)}</span></div>`}
            ${cashRoundingLine(p)}
            <div class="rs-total-row rs-grand-total"><span>Total</span><span>${money(p.grand_total || 0)}</span></div>
            ${savingsLine(p)}
            ${exchangeLines(p)}
            <button class="rs-pay" id="pay" ${cartEmpty() || !registerIsOpen() || openingLocked() || hasZeroPrice() ? "disabled" : ""}><span>${esc(payButton(p).label)}</span><span>${money(payButton(p).amount || 0)}</span></button>
          </div>
        </aside>
      </div>`;
  }

  function pageView() {
    if (state.page === "open") return `<h1>${state.boot.choose_register ? "Choose a register" : state.boot.shift ? "Close register" : "Open register"}</h1><div id="open-close">Loading…</div>`;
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
  const DISPLAY_TIME_ZONE = "America/Edmonton";
  function zoneParts(date, zone) {
    const out = {};
    for (const part of new Intl.DateTimeFormat("en-US", {
      timeZone: zone, year: "numeric", month: "2-digit", day: "2-digit",
      hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23"
    }).formatToParts(date)) out[part.type] = Number(part.value);
    return out;
  }
  function renderRegisterTime(date, zone) {
    const parts = {};
    for (const part of new Intl.DateTimeFormat("en-US", {
      timeZone: zone, month: "short", day: "numeric", hour: "numeric",
      minute: "2-digit", hour12: true
    }).formatToParts(date)) parts[part.type] = part.value;
    return parts.month + " " + parts.day + ", " + parts.hour + ":" + parts.minute + " " + String(parts.dayPeriod).toUpperCase();
  }
  // Frappe stores naive datetimes in the site timezone. Legacy parked sales are naive UTC.
  function formatRegisterTime(value, sourceZone) {
    if (value == null || value === "") return "";
    const raw = String(value).trim();
    const m = raw.match(/^(\d{4})-(\d{2})-(\d{2})(?:[ T](\d{1,2}):(\d{2})(?::(\d{2})(?:\.\d+)?)?)?\s*(Z|[+-]\d{2}(?::?\d{2})?)?$/i);
    if (!m) return raw;
    const wall = Date.UTC(+m[1], +m[2] - 1, +m[3], +(m[4] || 0), +(m[5] || 0), +(m[6] || 0));
    let guess = wall;
    if (m[7]) {
      const offset = m[7].toUpperCase();
      if (offset !== "Z") {
        const digits = offset.slice(1).replace(":", "");
        const minutes = (+digits.slice(0, 2)) * 60 + (+digits.slice(2, 4) || 0);
        guess -= (offset[0] === "-" ? -1 : 1) * minutes * 60000;
      }
    } else {
      let source = sourceZone || (state.boot && state.boot.time_zone) || DISPLAY_TIME_ZONE;
      try { new Intl.DateTimeFormat("en-US", { timeZone: source }); }
      catch (e) { source = DISPLAY_TIME_ZONE; }
      if (source === DISPLAY_TIME_ZONE) return renderRegisterTime(new Date(wall), "UTC");
      for (let i = 0; i < 3; i++) {
        const p = zoneParts(new Date(guess), source);
        const represented = Date.UTC(p.year, p.month - 1, p.day, p.hour, p.minute, p.second);
        const diff = wall - represented;
        guess += diff;
        if (!diff) break;
      }
    }
    const instant = new Date(guess);
    return isNaN(instant.getTime()) ? raw : renderRegisterTime(instant, DISPLAY_TIME_ZONE);
  }
  function formatInvoiceTime(inv) {
    if (!inv || !inv.posting_date) return "";
    return formatRegisterTime(String(inv.posting_date).slice(0, 10) + " " + String(inv.posting_time || "00:00:00"));
  }
  function formatParkedTime(p) {
    return p.on_server ? formatRegisterTime(p.modified) : formatRegisterTime(p.parked_at || p.modified, "UTC");
  }

  function optionList(values, selected) {
    const opts = ['<option value="">All</option>'].concat((values || []).map((v) => `<option value="${esc(v)}" ${v === selected ? "selected" : ""}>${esc(v)}</option>`));
    return opts.join("");
  }
  function canReturnSale(r) {
    return !!r.can_return;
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
      <table class="rs-table rs-history-table">
        <thead><tr><th></th><th>Receipt</th><th>Customer</th><th>Sold by</th><th>Note</th><th>Sale total</th><th>Status</th><th></th></tr></thead>
        <tbody>
          ${d.rows.map((r) => `<tr>
            <td><button class="rs-link" data-expand="${esc(r.doctype)}:${esc(r.name)}">▸</button></td>
            <td class="rs-history-receipt">${esc(r.name)}${r.exchange_ref ? `<div class="rs-history-exchange">Exchange with ${esc(r.exchange_ref)}</div>` : ""}<div>${esc(formatInvoiceTime(r))}</div></td>
            <td>${esc(r.customer_name || "")}<div>${esc(r.email || "")} ${esc(r.phone || "")}</div></td>
            <td>${esc(r.owner)}<div>${esc(r.outlet || "")}</div></td>
            <td>${esc(r.remarks || "")}</td>
            <td>${money(r.grand_total)}</td>
            <td><span class="rs-history-status ${(() => {
            const status = String(r.status_label || r.status || '').trim().toLowerCase();
            return status === 'completed' ? 'completed' : status === 'returned' ? 'returned' : 'pending';
          })()}">${esc(r.status_label || r.status)}</span></td>
            <td class="rs-history-actions"><div class="rs-history-buttons">${canReturnSale(r) ? `<button class="rs-btn" data-return="${esc(r.doctype)}:${esc(r.name)}" data-till="${r.till_return ? 1 : 0}">Return</button>` : ""} <button class="rs-btn" data-print="${esc(r.doctype)}:${esc(r.name)}">Print receipt</button> <button class="rs-btn" data-gift-print="${esc(r.doctype)}:${esc(r.name)}">Gift receipt</button></div></td>
          </tr>
          ${h.expanded === r.doctype + ":" + r.name ? `<tr><td colspan="8">
            <div class="rs-tabs"><button class="active">Sale details</button></div>
            <p>${esc(formatInvoiceTime(r))} · ${esc(r.customer_name || "No customer")} · Sold by ${esc(r.owner)} · ${money(r.grand_total)} · ${esc(r.status_label || "")}</p>
            ${(r.items || []).map((i) => `<div>${esc(i.qty)} &nbsp; ${esc(i.item_name)}${i.retail_line_note ? " — " + esc(i.retail_line_note) : ""} @ ${money(i.rate)}${lineDiscountTag(i)} <span style="float:right">${lineAmount(i)}</span></div>`).join("")}
            <p><strong>Note</strong><br>${esc(r.remarks || "")}</p>
            <div class="rs-total-row"><span>Subtotal</span><span>${money(r.net_total || r.grand_total)}</span></div>
            <div class="rs-total-row"><span>SALE TOTAL</span><span>${money(r.grand_total)}</span></div>
            ${(r.payments || []).map((p) => `<div class="rs-total-row"><span>${esc(p.mode_of_payment)}</span><span>${money(p.amount)}</span></div>`).join("")}
            <div class="rs-total-row"><span>Balance</span><span>${money(r.outstanding_amount || 0)}</span></div>
            <p>${canReturnSale(r) ? `<button class="rs-btn primary" data-return="${esc(r.doctype)}:${esc(r.name)}" data-till="${r.till_return ? 1 : 0}">Return items</button>` : ""}
            ${Number(r.docstatus || 1) === 1 ? `<button class="rs-btn" data-print="${esc(r.doctype)}:${esc(r.name)}">Print receipt</button> <button class="rs-btn" data-gift-print="${esc(r.doctype)}:${esc(r.name)}">Gift receipt</button>` : ""}</p>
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
      <strong>${esc(p.park_note || p.name)}</strong> · ${esc(formatParkedTime(p))} · ${money(p.grand_total)}
      <div>${(p.items || []).map((i) => `${esc(i.qty)} × ${esc(i.item_name)}`).join(", ")}</div>
${p.card_draft ? '<div>' + esc(p.name) + ' · ' + (p.card_status === 'Timed Out' ? 'Card timed out' : 'Card payment: ' + esc(p.card_status)) + '</div>' : ''}
      <button class="rs-btn primary" data-retrieve="${esc(p.name)}">Continue sale</button>
${p.card_draft ? '<button class="rs-btn" data-discard-card="' + esc(p.name) + '">Discard sale</button>' : ''}
    </div>`).join("");
  }

  function payScreen() {
    const p = state.priced || {};
    const ex = exchangeOf(p);
    const refund = ex ? Number(ex.refund) : 0;
    const nothingDue = !!ex && !refund && !Number(p.remaining);
    const modes = (state.boot.modes || []).filter((m) => !m.hidden);
    const hasCustomer = !!(state.cart.customer && state.cart.customer !== state.boot.customer);
    return `<div class="rs-pay-screen">
      <section class="rs-pay-left">
        <button class="rs-btn" id="back-cart">← Back to sale</button>
        ${(p.items || []).map((i) => `<div class="rs-total-row"><span>${i.qty} &nbsp; ${esc(i.item_name)}${lineDiscountTag(i)}${giftCardTag(i)}</span><span>${lineAmount(i)}</span></div>`).join("")}
        <div class="rs-notice-slot" data-register-notice></div>
        <div class="rs-total-row"><span>Subtotal</span><span>${money(p.discount_amount ? preDiscountSubtotal(p) : p.net_total)}</span></div>
        ${discountLine(p)}
        ${p.discount_amount ? `<div class="rs-total-row"><span>Net</span><span>${money(p.net_total)}</span></div>` : ""}
        ${cashRoundingLine(p)}
        ${(p.taxes || []).map((t) => `<div class="rs-total-row"><span>${esc(taxLabel(t))}</span><span>${money(t.tax_amount)}</span></div>`).join("")}
        <div class="rs-total-row rs-grand-total"><span>Total, ${esc(p.item_count || itemCount())} item${Number(p.item_count || itemCount()) === 1 ? "" : "s"}</span><span>${money(p.grand_total)}</span></div>
        ${savingsLine(p)}
        ${(state.cart.payments || []).map((pay) => `<div class="rs-total-row"><span>${esc(pay.mode_of_payment)}</span><span>${money(pay.amount)}</span></div>`).join("")}
        ${returnLines().map((i) => `<div class="rs-total-row"><span>−${esc(i.qty)} &nbsp; ${esc(i.item_name)} (return)</span><span>${returnAmount(i)}</span></div>`).join("")}
        ${exchangeLines(p)}
        <div class="rs-total-row"><strong>Left to pay</strong><strong>${money(p.remaining || 0)}</strong></div>
      </section>
      <section class="rs-pay-right">
        ${customerBox()}
        <div id="pay-notice" class="rs-pay-notice" hidden></div>
        ${refund ? `<p>Refund ${money(refund)} with:</p>
        <div class="rs-modes">${(ex.refund_modes || []).map((m) => `<button data-refund-mode="${esc(m.mode_of_payment)}" ${m.max != null && refund > Number(m.max) + 0.009 ? "disabled" : ""}>${esc(m.mode_of_payment)}</button>`).join("") || "<p>This register has no way to refund it. Ask a manager to do the return in the Desk.</p>"}</div>
        <p>To refund a card, ask a manager to do the return in the Desk.</p>` : nothingDue ? `<p>The returned items pay for the new ones.</p>
        <button class="rs-btn primary" id="finish-exchange">Finish exchange</button>` : `
        <label class="rs-pay-label" for="pay-amount">Amount to take ($)</label>
        <input id="pay-amount" type="number" step="0.01" inputmode="decimal" value="${esc(Number(state.payAmount || p.remaining || p.grand_total || 0).toFixed(2))}">
${state.cart.name && (state.cart.payments || []).length && Number(p.remaining) <= 0 ? '<button class="rs-btn primary" id="finish-saved-sale">Finish saved sale</button>' : ''}
        <p class="rs-pay-hint">To split the payment, type a smaller amount first.</p>
        <div class="rs-modes">
          ${modes.map((m) => `<button ${m.card_off ? `class="rs-mode-off" aria-disabled="true" data-off="${esc(m.off_reason)}"` : m.accepted ? "" : "disabled title='Not available on the web register yet'"} data-mode="${esc(m.mode_of_payment)}" data-cash="${m.is_cash ? 1 : 0}" data-card="${m.is_card ? 1 : 0}" data-gift="${m.is_gift_card || m.is_expired_gift_card ? 1 : 0}">${esc(m.label || m.mode_of_payment)}</button>`).join("")}
        </div>
        <p class="rs-pay-more">${hasCustomer ? "Other ways to pay" : "Other ways to pay. Add a customer above to use them."}</p>
        <div class="rs-modes rs-modes-more">
          <button data-special="loyalty" ${hasCustomer ? "" : "disabled"}>Loyalty</button>
          <button data-special="layaway" ${hasCustomer ? "" : "disabled"}>Layaway</button>
          <button data-special="credit" ${hasCustomer ? "" : "disabled"}>Store credit</button>
          <button data-special="account" ${hasCustomer && !ex ? "" : "disabled"}>On account</button>
        </div>`}
      </section>
    </div>${state.modal ? modalView() : ""}`;
  }

  // What a customer is likely to hand over: the amount rounded up to the next bill.
  function likelyCash(due) {
    const amounts = [5, 10, 20, 50, 100].map((bill) => Math.ceil((Number(due) - 0.001) / bill) * bill);
    return [...new Set(amounts)].filter((n) => n > Number(due) + 0.001).sort((a, b) => a - b).slice(0, 4);
  }
  function modalView() {
    const m = state.modal;
    if (m.type === "open-price") return overlay('<div role="dialog" aria-modal="true" aria-labelledby="open-price-title">' +
      '<h2 id="open-price-title">Enter price</h2>' +
      '<p>' + esc(m.item.item_name || m.item.item_code) + '</p>' +
      '<label for="open-price-value">Price ($)</label>' +
      '<input id="open-price-value" type="number" min="0.01" step="0.01" inputmode="decimal" placeholder="Enter price">' +
      '<div class="rs-error" id="open-price-err" role="alert"></div>' +
      '<div class="row"><button type="button" class="rs-btn" id="modal-close">Cancel</button>' +
      '<button type="button" class="rs-btn primary" id="open-price-add">Add to sale</button></div></div>');
    if (m.type === "park") return overlay(`<h2>Park this sale with a note</h2>
      <p>Add a note so the next person who continues this sale can identify it.</p>
      <input id="park-note" placeholder="Enter a note">
      <div class="row"><button class="rs-btn primary" id="park-confirm">Park sale</button></div>`);
    if (m.type === "retrieve") return overlay(`<h2>Retrieve sale</h2>${parkedList()}`);
    if (m.type === "discount") return overlay(`<h2>Add discount</h2>
      <div class="rs-disc-list">
        ${(m.rules || []).map((r) => `<button class="rs-btn" ${r.reason ? "disabled" : `data-rule="${esc(r.name)}"`}>${esc(r.title)}${r.discount_percentage ? " · " + r.discount_percentage + "%" : r.discount_amount ? " · " + money(r.discount_amount) : ""}${r.coupon_code ? " · " + esc(r.coupon_code) : ""}${r.reason ? `<small>${esc(r.reason)}</small>` : ""}</button>`).join("") || "<p>No discounts are set up.</p>"}
      </div>
      <p>Or enter a discount</p>
      <div class="rs-disc-entry">
        <div class="rs-seg"><button type="button" data-dtype="%" aria-pressed="${m.kind !== "$"}" class="${m.kind !== "$" ? "active" : ""}">%</button><button type="button" data-dtype="$" aria-pressed="${m.kind === "$"}" class="${m.kind === "$" ? "active" : ""}">$</button></div>
        <input id="disc-val" type="number" min="0" step="0.01" inputmode="decimal" aria-label="Discount" value="${esc(m.value || "")}" placeholder="${m.kind === "$" ? "$" : "%"}">
      </div>
      ${hasSaleDiscount() ? '<button type="button" class="rs-link" id="disc-clear">Remove discount</button>' : ""}
      <p>This discount will be applied to all items</p>
      <p>Max for your role: ${state.boot.discount_limit == null ? "no limit" : state.boot.discount_limit + "%"}</p>
      <div class="rs-error" id="disc-err"></div>
      <div class="row"><button class="rs-btn" id="modal-close">Cancel</button><button class="rs-btn primary" id="disc-add">Add</button></div>`);
    if (m.type === "customer") return overlay(`<h2>Add customer</h2>
      <div class="rs-form-grid">
        <div><label for="c-first">First name</label><input id="c-first" autocomplete="off" value="${esc(m.first || "")}"></div>
        <div><label for="c-last">Last name</label><input id="c-last" autocomplete="off" value="${esc(m.last || "")}"></div>
        <div><label for="c-mobile">Phone</label><input id="c-mobile" type="tel" autocomplete="off" value="${esc(m.mobile || "")}"></div>
        <div><label for="c-email">Email</label><input id="c-email" type="email" autocomplete="off" value="${esc(m.email || "")}"></div>
      </div>
      <p class="rs-pay-hint">The email address is used to send digital receipts.</p>
      <details class="rs-customer-more"><summary>Company, address and note</summary>
        <div class="rs-form-grid">
          <div><label for="c-company">Company name</label><input id="c-company" autocomplete="off"></div>
          <div><label for="c-group">Customer group</label><select id="c-group">${(m.groups || []).map((g) => `<option>${esc(g)}</option>`).join("")}</select></div>
          <div><label for="c-street">Street address</label><input id="c-street" autocomplete="off"></div>
          <div><label for="c-city">City</label><input id="c-city" autocomplete="off" value="${esc((state.boot.customer_address_defaults || {}).city || "")}"></div>
          <div><label for="c-state">Province</label><input id="c-state" autocomplete="off" value="${esc((state.boot.customer_address_defaults || {}).province || "")}"></div>
          <div><label for="c-pin">Postal code</label><input id="c-pin" autocomplete="off"></div>
          <div><label for="c-country">Country</label><input id="c-country" autocomplete="off" value="${esc((state.boot.customer_address_defaults || {}).country || "")}"></div>
        </div>
        <label for="c-note">Note</label><textarea id="c-note" rows="2"></textarea>
      </details>
      <div class="rs-error" id="cust-err"></div>
      <div class="row"><button class="rs-btn" id="modal-close">Cancel</button><button class="rs-btn primary" id="cust-save">Add customer</button></div>`);
    if (m.type === "promo") return overlay(`<h2>Add promo code</h2>
      <input id="promo-code" placeholder="Enter the promo code" aria-label="Promo code" autocomplete="off">
      <div class="rs-error" id="promo-err"></div>
      <div class="row"><button class="rs-btn" id="modal-close">Cancel</button><button class="rs-btn primary" id="promo-add" disabled>Add</button></div>`);
    if (m.type === "cash") return overlay(`<h2>Cash</h2>
      <p class="rs-cash-due"><span>To pay</span><strong>${money(m.due.cash_due)}</strong></p>
      ${m.due.direction ? `<p class="rs-pay-hint">Rounded ${m.due.direction} from ${money(m.due.grand_total)}</p>` : ""}
      <label for="cash-given">Cash received ($)</label>
      <input id="cash-given" type="number" step="0.01" inputmode="decimal">
      <div class="rs-quick">
        <button class="rs-btn" data-given="${m.due.cash_due}">Exact ${money(m.due.cash_due)}</button>
        ${likelyCash(m.due.cash_due).map((n) => `<button class="rs-btn" data-given="${n}">${money(n)}</button>`).join("")}
      </div>
      <p id="cash-change"></p>
      <div class="row"><button class="rs-btn" id="modal-close">Cancel</button><button class="rs-btn primary" id="cash-confirm" disabled>Take cash</button></div>`);
    if (m.type === "sell-gift") return overlay(`<div role="dialog" aria-modal="true" aria-labelledby="sell-gift-title"><h2 id="sell-gift-title">Sell a gift card</h2>
      <label for="sell-gift-code">Card number</label>
      <input id="sell-gift-code" autocomplete="off" placeholder="Scan or type the number on the card">
      <div id="sell-gift-camera"></div>
      <p><button type="button" class="rs-link" id="sell-gift-scan">Scan with the camera</button></p>
      <p><button type="button" class="rs-link" id="sell-gift-new">No printed card? Create a number</button></p>
      <label for="sell-gift-amount">Amount ($)</label>
      <input id="sell-gift-amount" type="number" min="0.01" step="0.01" inputmode="decimal" placeholder="Enter amount">
      <div class="rs-quick">${[25, 50, 75, 100].map((n) => `<button type="button" class="rs-btn" data-gift-amount="${n}">$${n}</button>`).join("")}</div>
      <div class="rs-error" id="sell-gift-err" role="alert"></div>
      <div class="row"><button type="button" class="rs-btn" id="modal-close">Cancel</button><button type="button" class="rs-btn primary" id="sell-gift-add">Add to sale</button></div></div>`);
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
      search.oninput = typeSearch;
      search.onkeydown = (e) => {
        const box = root.querySelector("#results");
        if (pickWithKeys(e, box)) return;
        if (e.key === "Enter") { e.preventDefault(); enterSearch(); }
      };
    }
    bindSellGiftCard();
    root.querySelectorAll(".rs-tile[data-item]").forEach((t) => t.onclick = async () => {
      if (!registerIsOpen() && !openingLocked()) { state.page = "open"; render(); loadOpenClose(); return; }
      if (!(await ensureOpeningCurrent())) return;
      await addItem(await call("retail_store.pos.register.get_item", { item_code: t.dataset.item, pos_profile: state.boot.pos_profile }));
    });
    root.querySelectorAll("[data-del]").forEach((b) => b.onclick = () => { state.cart.items.splice(Number(b.dataset.del), 1); price(); });
    root.querySelectorAll("[data-expand-line]").forEach((b) => b.onclick = () => { const i = Number(b.dataset.expandLine); state.cart.expanded = state.cart.expanded === i ? null : i; render(); });
    root.querySelectorAll("[data-qty]").forEach((b) => b.onclick = async () => {
      const cart = state.cart;
      if (state.boot.opening_status && !(await ensureOpeningCurrent())) return;
      const i = Number(b.dataset.qty);
      if (state.cart !== cart || !cart.items[i]) return;
      state.cart.items[i].qty = Math.max(1, Number(state.cart.items[i].qty) + Number(b.dataset.step)); price();
    });
    root.querySelectorAll("[data-qty-input]").forEach((inp) => inp.onchange = async () => {
      const cart = state.cart, value = inp.value, i = Number(inp.dataset.qtyInput);
      if (state.boot.opening_status && !(await ensureOpeningCurrent())) return;
      if (state.cart !== cart || !cart.items[i]) return;
      cart.items[i].qty = Math.max(1, Number(value || 1)); price();
    });
    root.querySelectorAll("[data-line-price], [data-line-discount]").forEach((inp) => {
      inp.onchange = () => {
        if (inp.dataset.linePrice != null) editCartLine(Number(inp.dataset.linePrice), "price", inp.value);
        else editCartLine(Number(inp.dataset.lineDiscount), "discount", inp.value);
      };
      inp.onkeydown = (e) => {
        if (e.key === "Enter") { e.preventDefault(); inp.blur(); }
      };
    });
    root.querySelectorAll("[data-line-type]").forEach((btn) => {
      // Commit the current input value through the toggle without triggering change first.
      btn.onmousedown = (e) => e.preventDefault();
      btn.onclick = () => {
        const idx = Number(btn.dataset.lineIndex);
        const item = state.cart.items[idx];
        const type = btn.dataset.lineType;
        if (!item || (item.line_discount_type === "$" ? "$" : "%") === type) return;
        const input = root.querySelector('[data-line-discount="' + idx + '"]');
        editCartLine(idx, "type", input ? input.value : "0", type);
      };
    });
    root.querySelectorAll("[data-line-note]").forEach((inp) => inp.onchange = () => { state.cart.items[Number(inp.dataset.lineNote)].note = inp.value; });
    const park = root.querySelector("#park"); if (park) park.onclick = () => { state.modal = { type: "park" }; render(); };
    const retrieve = root.querySelector("#retrieve"); if (retrieve) retrieve.onclick = async () => {
      state.modal = { type: "retrieve" }; render();
      await refreshParked();
      if (state.modal && state.modal.type === "retrieve") render();
    };
    const discount = root.querySelector("#discount"); if (discount) discount.onclick = async () => {
      const rules = await call("retail_store.pos.register_discounts.list_selectable_discounts", { pos_profile: state.boot.pos_profile, customer: state.cart.customer || state.boot.customer });
      state.modal = { type: "discount", ...typedDiscount(), rules };
      render();
    };
    const promo = root.querySelector("#promo"); if (promo) promo.onclick = () => { state.modal = { type: "promo" }; render(); };
    const noteToggle = root.querySelector("#note-toggle"); if (noteToggle) noteToggle.onclick = () => { state.noteOpen = !state.noteOpen; render(); };
    const note = root.querySelector("#sale-note"); if (note) note.onchange = () => { state.cart.remarks = note.value; price(); };
    root.querySelectorAll("#discard-header").forEach((b) => b.onclick = discardSale);
    const goOpen = root.querySelector("#go-open"); if (goOpen) goOpen.onclick = () => { state.page = "open"; render(); loadOpenClose(); };
    const pay = root.querySelector("#pay"); if (pay) pay.onclick = async () => {
      if (state.boot.opening_status && registerIsOpen() && !(await ensureOpeningCurrent())) return;
      if (!checkOpenPrices()) return;
      if (!registerIsOpen()) { state.page = "open"; render(); loadOpenClose(); return; }
      await price();
      if (!checkOpenPrices()) return;
      state.page = "pay"; state.payAmount = ""; render();
    };
    const back = root.querySelector("#back-cart"); if (back) back.onclick = () => { if (state.cardWait || state.cardStarting) { showPayNotice("Finish the card payment first."); return; } state.page = "sell"; render(); };
    const payAmount = root.querySelector("#pay-amount"); if (payAmount) payAmount.onchange = () => { state.payAmount = payAmount.value; };
    root.querySelectorAll("[data-mode]").forEach((b) => b.onclick = () => takeMode(b));
    const cardCancel = root.querySelector("#card-cancel");
    if (cardCancel) cardCancel.onclick = cancelCardWait;
    const cardRecheck = root.querySelector("#card-recheck");
    if (cardRecheck) cardRecheck.onclick = recheckUnknownCard;
    const cardMark = root.querySelector("#card-mark-cancelled");
    const readerConfirmed = root.querySelector("#card-reader-confirmed");
    if (readerConfirmed && cardMark) readerConfirmed.onchange = () => {
      if (state.cardWait) state.cardWait.readerConfirmed = !!readerConfirmed.checked;
      cardMark.disabled = !readerConfirmed.checked;
    };
    if (cardMark) cardMark.onclick = markCardCancelled;
    root.querySelectorAll("[data-refund-mode]").forEach((b) => b.onclick = () => refundBy(b.dataset.refundMode));
    const finishExchange = root.querySelector("#finish-exchange");
    if (finishExchange) finishExchange.onclick = () => exclusive(async () => { await finishSale(); render(); });
    const finishSaved = root.querySelector("#finish-saved-sale");
    if (finishSaved) finishSaved.onclick = () => exclusive(async () => {
      if (state.cardWait || state.cardStarting) { showPayNotice("Finish the card payment first."); return; }
      await finishSale(); render();
    });
    root.querySelectorAll("[data-special]").forEach((b) => b.onclick = () => takeSpecial(b.dataset.special));
    root.querySelectorAll("#modal-close").forEach((close) => close.onclick = () => { state.modal = null; render(); });
    const openPriceAdd = root.querySelector("#open-price-add");
    if (openPriceAdd) openPriceAdd.onclick = confirmOpenPrice;
    const openPriceInput = root.querySelector("#open-price-value");
    if (openPriceInput) openPriceInput.onkeydown = (e) => {
      if (e.key === "Enter") { e.preventDefault(); confirmOpenPrice(); }
      else if (e.key === "Escape") { e.preventDefault(); state.modal = null; render(); }
    };
    const parkConfirm = root.querySelector("#park-confirm"); if (parkConfirm) parkConfirm.onclick = doPark;
    root.querySelectorAll("[data-retrieve]").forEach((b) => b.onclick = () => doRetrieve(b.dataset.retrieve));
    root.querySelectorAll("[data-discard-card]").forEach((b) => b.onclick = async () => {
      const name = b.dataset.discardCard;
      if (!(await rsConfirm("Discard sale " + name + "?"))) return;
      b.disabled = true;
      try {
        await call("retail_store.pos.register.discard_sale", { name, device_id: deviceId() });
        await refreshParked();
        render();
      } catch (e) {
        b.disabled = false;
        rsAlert(e.message);
      }
    });
    root.querySelectorAll("[data-dtype]").forEach((b) => b.onclick = () => {
      state.modal.value = val("#disc-val");
      state.modal.kind = b.dataset.dtype; render();
    });
    const discAdd = root.querySelector("#disc-add"); if (discAdd) discAdd.onclick = applyDiscount;
    root.querySelectorAll("[data-discount-off]").forEach((b) => b.onclick = () =>
      changeDiscount(b.dataset.discountOff === "picked" ? withoutPicked() : withoutTyped()));
    root.querySelectorAll("[data-line-discount-off]").forEach((b) => b.onclick = () =>
      editCartLine(Number(b.dataset.lineDiscountOff), "discount", "0"));
    const discClear = root.querySelector("#disc-clear"); if (discClear) discClear.onclick = () => changeDiscount({
      additional_discount_percentage: 0, discount_amount: 0,
      manual_sale_discount_percentage: 0, manual_sale_discount_amount: 0, manual_whole_sale: 0,
      pricing_rule: null, pricing_rule_title: null, coupon_code: "", discount_log: [],
    });
    root.querySelectorAll("[data-rule]").forEach((b) => b.onclick = async () => {
      try {
        const cart = state.cart;
        const priced = await call("retail_store.pos.register_discounts.apply_selectable_discount", { cart: cartPayload(), pricing_rule: b.dataset.rule });
        if (state.cart !== cart) return;
        Object.assign(state.cart, priced.cart || {});
        state.priced = priced; state.modal = null; render();
      } catch (e) { rsAlert(e.message); }
    });
    const custSave = root.querySelector("#cust-save"); if (custSave) custSave.onclick = saveNewCustomer;
    const promoInput = root.querySelector("#promo-code");
    const promoAdd = root.querySelector("#promo-add");
    if (promoInput && promoAdd) {
      promoInput.oninput = () => { promoAdd.disabled = !promoInput.value.trim(); };
      promoAdd.onclick = applyPromo;
    }
    root.querySelectorAll("[data-given]").forEach((b) => b.onclick = () => { root.querySelector("#cash-given").value = b.dataset.given; updateChange(); });
    const cashGiven = root.querySelector("#cash-given"); if (cashGiven) cashGiven.oninput = updateChange;
    const cashConfirm = root.querySelector("#cash-confirm"); if (cashConfirm) cashConfirm.onclick = confirmCash;
    const giftOk = root.querySelector("#gift-ok"); if (giftOk) giftOk.onclick = confirmGift;
    const customer = root.querySelector("#customer");
    if (customer) {
      customer.onfocus = () => customer.select();
      customer.oninput = typeCustomer;
      customer.onkeydown = (e) => { pickWithKeys(e, root.querySelector("#cust-results")); };
    }
    const customerRemove = root.querySelector("#customer-remove");
    if (customerRemove) customerRemove.onclick = () => applyCustomer(null, null);
    bindHistory();
    document.onkeydown = (e) => {
      if (e.defaultPrevented || state.cardWait || document.querySelector("#rs-dialog-host .rs-modal")) return;
      if (state.modal) {
        if (e.key === "Escape") { e.preventDefault(); state.modal = null; render(); }
        else if (e.key === "Enter" && !e.repeat && e.target.matches("#rs-register .rs-modal input")) {
          const ok = root.querySelector(".rs-modal .row .rs-btn.primary");
          if (ok) { e.preventDefault(); ok.click(); }
        }
        return;
      }
      const field = { F2: "#search", F4: "#customer" }[e.key] ||
        (!e.ctrlKey && !e.metaKey && !e.altKey && !e.target.matches("input,textarea,select") && { s: "#search", c: "#customer" }[e.key.toLowerCase()]);
      const input = field && root.querySelector(field);
      if (input) { e.preventDefault(); input.focus(); }
    };
  }

  // Product search. Typing lists matches. Enter, which scanners send, adds the one it found.
  let searchRound = 0;
  let searchTimer = null;
  let scans = Promise.resolve();
  function typeSearch() {
    clearTimeout(searchTimer);
    searchRound++;
    searchTimer = setTimeout(() => lookUp().catch(() => {}), 200);
  }
  function enterSearch() {
    const input = root.querySelector("#search");
    const text = input.value.trim();
    clearTimeout(searchTimer);
    searchRound++;
    if (!text) return;
    const round = searchRound;
    // Emptied now and looked up in order, so a fast second scan is neither lost nor joined to this one.
    input.value = "";
    closeList("#results");
    scans = scans.then(() => lookUp(text, round)).catch(() => {
      const box = root.querySelector("#search");
      if (box && !box.value) { box.value = text; box.select(); }
    });
  }
  async function lookUp(entered, round = searchRound) {
    const cart = state.cart;
    const typed = root.querySelector("#search");
    const q = entered || (typed ? typed.value.trim() : "");
    if (!q) { closeList("#results"); return; }
    if (!(await ensureOpeningCurrent())) return;
    const rows = await call("retail_store.pos.register.search_items", { query: q, pos_profile: state.boot.pos_profile });
    if (openingLocked()) { paintOpeningLock(); return; }
    if (state.cart !== cart) return;
    if (!entered && round !== searchRound) return;
    const input = root.querySelector("#search");
    if (!input) return;
    // A full code is added without Enter too, because not every scanner sends one.
    // exact is false when the code is of a product that isn't sold: then the cashier chooses.
    if (rows.length === 1 && (rows[0].exact || (entered && rows[0].exact !== false))) {
      if (!entered) { input.value = ""; searchRound++; }
      closeList("#results");
      await addItem(rows[0]);
      return;
    }
    if (entered && round !== searchRound) {
      rsAlert((rows.length ? "More than one product matches “" : "No product found for “") + q + "”. It was not added.");
      return;
    }
    if (entered) { input.value = q; input.select(); } // the next scan replaces it
    const box = root.querySelector("#results");
    box.hidden = false;
    box.innerHTML = rows.map((r) => `<button type="button" data-add="${esc(r.item_code)}">${picture(r.image)}<span class="rs-result-name">${esc(r.item_name)}<small>${esc(r.item_code)}${Number(r.stock_left) > 0 ? " · " + esc(r.stock_left) + " in stock" : ""}</small>${r.stock_left != null && Number(r.stock_left) <= 0 ? '<span class="rs-stock-warning">None left</span>' : ""}</span><span>${money(r.rate)}</span></button>`).join("") + (rows.length >= 20 ? "<p>These are the first 20 matches. Keep typing to narrow them down.</p>" : "") ||
      `<p>No product found for “${esc(q)}”.</p>`;
    box.querySelectorAll("[data-add]").forEach((btn) => btn.onclick = async () => {
      if (!(await ensureOpeningCurrent())) return;
      const item = await call("retail_store.pos.register.get_item", { item_code: btn.dataset.add, pos_profile: state.boot.pos_profile });
      const field = root.querySelector("#search");
      if (field) field.value = "";
      searchRound++;
      closeList("#results");
      await addItem(item);
    });
  }
  function closeList(selector) {
    const box = root.querySelector(selector);
    if (box) { box.innerHTML = ""; box.hidden = true; }
  }
  // Arrow keys move through a list under a field, Enter takes the marked row, Escape closes it.
  function pickWithKeys(e, box) {
    const rows = box && !box.hidden ? Array.from(box.querySelectorAll("button")) : [];
    if (e.key === "Escape" && box && !box.hidden) { e.preventDefault(); closeList("#" + box.id); return true; }
    if (!rows.length) return false;
    const at = rows.findIndex((row) => row.classList.contains("marked"));
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      const next = e.key === "ArrowDown" ? Math.min(at + 1, rows.length - 1) : Math.max(at - 1, 0);
      rows.forEach((row, i) => row.classList.toggle("marked", i === next));
      rows[next].scrollIntoView({ block: "nearest" });
      return true;
    }
    if (e.key === "Enter" && at >= 0) { e.preventDefault(); rows[at].click(); return true; }
    return false;
  }

  let customerRound = 0;
  let customerTimer = null;
  function typeCustomer() {
    clearTimeout(customerTimer);
    customerRound++;
    customerTimer = setTimeout(() => findCustomer().catch(() => {}), 200);
  }
  async function findCustomer() {
    const round = customerRound;
    const typed = root.querySelector("#customer");
    const q = typed ? typed.value.trim() : "";
    if (!q) { closeList("#cust-results"); return; }
    const rows = await call("retail_store.pos.register.search_customers", { query: q });
    const box = root.querySelector("#cust-results");
    if (round !== customerRound || !box) return;
    box.className = "rs-cust-drop";
    box.hidden = false;
    box.innerHTML = (rows.length ? rows.map((c) => `<button type="button" data-cust="${esc(c.name)}" data-name="${esc(c.customer_name)}"><strong>${esc(c.customer_name)}</strong><small>${esc([c.mobile_no, c.email_id].filter(Boolean).join(" · ") || c.name)}</small></button>`).join("") : `<p>No customer found for “${esc(q)}”.</p>`) +
      `<button type="button" id="new-cust">+ Add “${esc(q)}” as a new customer</button>`;
    box.querySelectorAll("[data-cust]").forEach((b) => b.onclick = () => { closeList("#cust-results"); applyCustomer(b.dataset.cust, b.dataset.name); });
    root.querySelector("#new-cust").onclick = async () => {
      const opts = await call("retail_store.pos.register.customer_form_options", { pos_profile: state.boot.pos_profile });
      state.modal = { type: "customer", ...newCustomerFrom(q), groups: opts.customer_groups || [] };
      render();
    };
  }
  // Puts what was typed in the search in the field it belongs to.
  function newCustomerFrom(text) {
    if (text.includes("@")) return { email: text };
    if (/^[\d\s()+.-]+$/.test(text)) return { mobile: text };
    const [first, ...last] = text.split(/\s+/);
    return { first, last: last.join(" ") };
  }
  document.addEventListener("mousedown", (e) => {
    if (!e.target.closest) return;
    if (!e.target.closest(".rs-search")) closeList("#results");
    if (!e.target.closest(".rs-customer-field")) {
      closeList("#cust-results");
      // Text that was typed but not chosen is not the customer of this sale.
      const field = root.querySelector("#customer");
      if (field) { customerRound++; clearTimeout(customerTimer); field.value = state.cart.customer_name || ""; }
    }
  });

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
    root.querySelectorAll("[data-return-item]").forEach((b) => b.onclick = async () => {
      if (state.boot.opening_status && !(await ensureOpeningCurrent())) return;
      if (!state.cart.exchange) return;
      const src = (state.returnSource.items || []).find((i) => i.row === b.dataset.returnItem);
      const left = src ? roundMoney(Number(src.returnable_qty) - returnedQty(src.row)) : 0;
      if (left <= 0) return;
      const lines = state.cart.exchange.return_items;
      const line = lines.find((i) => i.row === src.row);
      if (line) line.qty = roundMoney(Number(line.qty) + Math.min(1, left));
      else lines.push({ row: src.row, item_code: src.item_code, item_name: src.item_name, image: src.image, rate: src.rate, qty: Math.min(1, left) });
      await price();
    });
    root.querySelectorAll("[data-return-del]").forEach((b) => b.onclick = async () => {
      state.cart.exchange.return_items = returnLines().filter((i) => i.row !== b.dataset.returnDel);
      await price();
    });
    root.querySelectorAll("[data-print]").forEach((b) => b.onclick = () => { const [dt, name] = b.dataset.print.split(":"); openReceipt(dt, name, false); });
    root.querySelectorAll("[data-gift-print]").forEach((b) => b.onclick = () => { const [dt, name] = b.dataset.giftPrint.split(":"); openReceipt(dt, name, true); });
    root.querySelectorAll("[data-return]").forEach((b) => b.onclick = async () => {
      const [doctype, name] = b.dataset.return.split(":");
      if (b.dataset.till !== "1") {
        if (!(await rsConfirm("This sale can't be refunded at the register. Make a draft credit note for a manager to finish in the Desk?"))) return;
        try {
          const ret = await call("retail_store.pos.register.process_return", { doctype, name, pos_profile: state.boot.pos_profile });
          rsAlert("Credit note " + ret.name + " is saved as a draft. A manager finishes it in the Desk.");
        } catch (e) { rsAlert(e.message); }
        return;
      }
      if (!cartEmpty()) { rsAlert("Finish, park or discard the current sale first."); return; }
      location.href = "/register?view=sell&return_against=" + encodeURIComponent(doctype + ":" + name);
    });
  }

  async function loadHistory() {
    state.history.data = await call("retail_store.pos.register.sales_history", { filters: state.history.filters, start: state.history.start, limit: state.history.limit });
  }

  async function addItem(item) {
    if (state.boot && state.boot.opening_status && (registerIsOpen() || openingLocked())) {
      const cart = state.cart;
      if (!(await ensureOpeningCurrent())) return;
      if (state.cart !== cart) return;
    }
    if (!registerIsOpen()) {
      state.page = "open";
      render();
      loadOpenClose();
      return;
    }
    if (state.modal && state.modal.type === "open-price") {
      const input = root.querySelector("#open-price-value");
      if (input) input.focus();
      return;
    }
    if (item.is_gift_card) { openSellGiftCard(); return; }
    rememberStock([item]);
    const open = item.open_price === true || (item.open_price == null && Number(item.rate || 0) <= 0);
    if (open) {
      if (state.page !== "sell") state.page = "sell";
      state.modal = { type: "open-price", item: item, cart: state.cart };
      render();
      const input = root.querySelector("#open-price-value");
      if (input) input.focus();
      return;
    }
    const existing = state.cart.items.find((i) => i.item_code === item.item_code && !i.open_price);
    if (existing) existing.qty += 1;
    else state.cart.items.push({
      item_code: item.item_code, item_name: item.item_name, image: item.image, qty: 1, rate: item.rate,
      price_list_rate: item.rate || 0, open_price: false
    });
    await price();
  }

  function openSellGiftCard() {
    state.page = "sell";
    state.modal = { type: "sell-gift", cart: state.cart };
    render();
    const input = root.querySelector("#sell-gift-code");
    if (input) input.focus();
  }
  let giftScan = null;
  function stopGiftScan() { if (giftScan) giftScan(); giftScan = null; }
  function bindSellGiftCard() {
    if (!state.modal || state.modal.type !== "sell-gift") stopGiftScan();
    const tile = root.querySelector("#sell-gift-card");
    if (tile) tile.onclick = async () => { if (await ensureOpeningCurrent()) openSellGiftCard(); };
    const code = root.querySelector("#sell-gift-code"), amount = root.querySelector("#sell-gift-amount");
    if (!code) return;
    stopGiftScan();
    root.querySelector("#sell-gift-scan").onclick = () => {
      stopGiftScan();
      giftScan = window.rsScan(root.querySelector("#sell-gift-camera"), (text) => { code.value = window.rsCardNumber(text); amount.focus(); });
    };
    code.oninput = amount.oninput = () => { root.querySelector("#sell-gift-err").textContent = ""; };
    // A scanner types the number and presses Enter.
    code.onkeydown = (e) => { if (e.key === "Enter") { e.preventDefault(); code.value = window.rsCardNumber(code.value); amount.focus(); } };
    amount.onkeydown = (e) => { if (e.key === "Enter") { e.preventDefault(); confirmSellGiftCard(); } };
    root.querySelector("#sell-gift-new").onclick = async () => {
      code.value = await call("retail_store.pos.gift_card_sales.new_card_number");
      amount.focus();
    };
    root.querySelectorAll("[data-gift-amount]").forEach((b) => b.onclick = () => { amount.value = b.dataset.giftAmount; });
    root.querySelector("#sell-gift-add").onclick = confirmSellGiftCard;
  }
  async function confirmSellGiftCard() {
    return exclusive(async () => {
      const modal = state.modal;
      if (!modal || modal.type !== "sell-gift") return;
      const codeInput = root.querySelector("#sell-gift-code"), amountInput = root.querySelector("#sell-gift-amount");
      const code = window.rsCardNumber(codeInput.value), amount = roundMoney(amountInput.value);
      const refuse = (message, input) => { root.querySelector("#sell-gift-err").textContent = message; input.focus(); };
      if (!code) return refuse("Scan or type the card number.", codeInput);
      if (!(amount > 0)) return refuse("Enter an amount greater than 0.", amountInput);
      const cart = modal.cart;
      if (cart.items.some((i) => String(i.gift_card || "").toLowerCase() === code.toLowerCase())) return refuse("This card is already on the sale.", codeInput);
      if (!(await ensureOpeningCurrent())) return;
      try {
        await call("retail_store.pos.gift_card_sales.check_new_card", { code, company: state.boot.company });
      } catch (e) {
        if (state.modal === modal) refuse(e.message, codeInput);
        return;
      }
      if (state.modal !== modal || state.cart !== cart) return;
      const line = {
        item_code: "GIFT-CARD", item_name: "Gift Card", gift_card: code, qty: 1, rate: amount,
        price_list_rate: amount, open_price: true, line_edited: 1
      };
      cart.items.push(line);
      state.modal = null;
      render();
      try {
        await price();
        const priced = ((state.priced && state.priced.items) || []).find((i) => i.gift_card === code);
        if (priced) { line.item_code = priced.item_code; line.item_name = priced.item_name; }
      } catch (e) {
        // For example a discount on the sale, which a gift card can't have.
        cart.items = cart.items.filter((i) => i !== line);
        if (state.cart === cart) render();
      }
    });
  }

  async function confirmOpenPrice() {
    const modal = state.modal;
    if (!modal || modal.type !== "open-price") return;
    const input = root.querySelector("#open-price-value");
    if (state.boot && state.boot.opening_status) {
      if (!(await ensureOpeningCurrent())) return;
      if (state.modal !== modal || state.cart !== modal.cart) return;
    }
    const value = roundMoney(input ? input.value : 0);
    const raw = input && input.value !== "" ? Number(input.value) : 0;
    if (!Number.isFinite(raw) || raw <= 0 || value <= 0) {
      root.querySelector("#open-price-err").textContent = "Enter a price greater than 0.";
      if (input) input.focus();
      return;
    }
    state.modal = null;
    if (state.cart !== modal.cart) { render(); return; }
    const item = modal.item;
    state.cart.items.push({
      item_code: item.item_code, item_name: item.item_name, image: item.image, qty: 1, rate: value,
      price_list_rate: value, open_price: true, line_edited: 1
    });
    render();
    try { await price(); } catch (e) { rsAlert(e.message); }
  }

  async function doPark() {
    if (cartEmpty()) return;
    if (state.boot && state.boot.opening_status && !(await ensureOpeningCurrent())) return;
    const refusal = state.cardWait ? "Finish the card payment first." :
      (state.cart.payments || []).length ? "This sale already has a payment. Finish it, or discard it." :
      state.cart.exchange ? "A return can't be parked. Finish it, or discard it." : "";
    if (refusal) { state.modal = null; render(); rsAlert(refusal); return; }
    const note = (root.querySelector("#park-note") || {}).value || "";
    const rows = readParked();
    const saved = JSON.parse(JSON.stringify(state.cart));
    if (saved.parked_ref) writeParked(rows.filter((p) => p.name !== saved.parked_ref));
    saved.draft = saved.name || saved.draft;
    saved.name = "park-" + Date.now();
    saved.park_note = note;
    saved.parked_at = new Date().toISOString();
    saved.modified = saved.parked_at;
    saved.grand_total = (state.priced && state.priced.grand_total) || 0;
    delete saved.parked_ref;
    writeParked(readParked().concat([saved]));
    state.cart = emptyCart();
    if (state.boot.taxes_and_charges) state.cart.taxes_and_charges = state.boot.taxes_and_charges;
    state.modal = null; state.priced = null;
    render();
    await refreshParked();
    render();
  }
  async function doRetrieve(name) {
    if (state.boot && state.boot.opening_status && openingLocked()) { paintOpeningLock(); return; }
    if (state.boot && state.boot.opening_status && registerIsOpen() && !(await ensureOpeningCurrent())) return;
    const rows = readParked();
    if (!cartEmpty()) { state.modal = null; render(); rsAlert("Finish, park or discard the current sale first."); return; }
    const draft = (state.parked || []).find((p) => p.name === name && p.on_server);
    if (draft) return retrieveDraft(name);
    const sale = rows.find((p) => p.name === name);
    if (!sale) { rsAlert("That parked sale is no longer on this browser."); return; }
    state.cart = Object.assign(emptyCart(), {
      items: sale.items || [], customer: sale.customer || null, customer_name: sale.customer_name || null, remarks: sale.remarks || "",
      coupon_code: sale.coupon_code || "", additional_discount_percentage: sale.additional_discount_percentage || 0,
      discount_amount: sale.discount_amount || 0, taxes_and_charges: sale.taxes_and_charges, payments: [],
      name: sale.draft || null, parked_ref: name, park_note: sale.park_note || "", pricing_rule: sale.pricing_rule || null,
      pricing_rule_title: sale.pricing_rule_title || null, discount_log: sale.discount_log || [],
      discount_applied_by: sale.discount_applied_by || null,
      manual_sale_discount_percentage: sale.manual_sale_discount_percentage || 0,
      manual_sale_discount_amount: sale.manual_sale_discount_amount || 0,
      manual_whole_sale: sale.manual_whole_sale || 0,
      redeem_loyalty_points: sale.redeem_loyalty_points || 0,
    });
    state.returnSource = null;
    writeParked(rows.filter((p) => p.name !== name));
    state.modal = null; state.page = "sell";
    await price();
  }
  // Continues a draft with the prices and payments it was saved with.
  async function retrieveDraft(name) {
    const sale = await call("retail_store.pos.register.retrieve_sale", { name, device_id: deviceId() });
    if (!sale.cart) { rsAlert("This sale can't be continued here. Ask a manager to finish it in the Desk."); return; }
    state.cart = Object.assign(emptyCart(), sale.cart, { name: sale.name, payments: sale.payments || [], customer_name: sale.customer_name });
    state.returnSource = null;
    state.modal = null; state.page = "sell";
    if (sale.card_attempt) {
      const attempt = sale.card_attempt;
      const timeout = cardTimeoutSeconds(attempt.timeout_seconds);
      state.page = "pay";
      state.priced = sale;
      state.cardWait = {
        transaction: attempt.transaction, amount: attempt.amount,
        timedOut: attempt.status === "Timed Out", unknown: attempt.status === "Timed Out",
        finishing: attempt.status === "Timed Out",
        deadline: Date.now() + timeout * 1000, timeoutSeconds: timeout
      };
      render();
      if (attempt.status === "Pending") scheduleCardPoll();
      await refreshParked();
      render();
      return;
    }
    await refreshParked();
    await price();
    const returned = (state.priced && state.priced.exchange && state.priced.exchange.items) || [];
    returnLines().forEach((line) => { line.item_name = (returned.find((i) => i.row === line.row) || {}).item_name; });
    render();
  }
  async function discardSale() {
    const cart = state.cart;
    if (state.cardStarting || (state.cardWait && !state.cardWait.timedOut)) { rsAlert("Finish the card payment first."); return; }
    const parkedRef = cart.parked_ref || (/^park-/.test(String(cart.name || "")) ? cart.name : null);
    if (cartEmpty() && !parkedRef) return;
    if (!(await rsConfirm("Discard this sale?"))) return;
    if (state.cart !== cart) return;
    const draft = cart.name;
    if (draft && !/^park-/.test(String(draft))) {
      await call("retail_store.pos.register.discard_sale", { name: draft, device_id: deviceId() });
    }
    if (parkedRef) {
      const rows = readParked();
      if (rows.some((p) => p.name === parkedRef)) writeParked(rows.filter((p) => p.name !== parkedRef));
    }
    state.cart = emptyCart();
    if (state.boot.taxes_and_charges) state.cart.taxes_and_charges = state.boot.taxes_and_charges;
    state.modal = null; state.priced = null;
    state.returnSource = null;
    state.noteOpen = false;
    state.payAmount = "";
    state.page = "sell";
    render();
    await refreshParked();
    render();
  }
  // The whole-sale discount typed by the cashier, without what a promotion gives.
  function typedDiscount() {
    const cart = state.cart;
    const beside = Number(cart.manual_sale_discount_percentage) || Number(cart.manual_sale_discount_amount);
    const promo = cart.pricing_rule && !cart.coupon_code;
    const percent = beside ? cart.manual_sale_discount_percentage : promo ? 0 : cart.additional_discount_percentage;
    const amount = beside ? cart.manual_sale_discount_amount : promo ? 0 : cart.discount_amount;
    return !Number(percent) && Number(amount) ? { kind: "$", value: amount } : { kind: "%", value: percent || "" };
  }
  function hasSaleDiscount() {
    return !!(state.cart.pricing_rule || state.cart.coupon_code || Number(typedDiscount().value));
  }
  // The changes that take off the picked discount or promo code, and keep the typed one.
  function withoutPicked() {
    const c = state.cart, changes = { pricing_rule: null, pricing_rule_title: null, coupon_code: "", discount_log: keptLog("manual") };
    if (c.coupon_code) return changes;
    return Object.assign(changes, {
      additional_discount_percentage: Number(c.manual_sale_discount_percentage) || 0,
      discount_amount: Number(c.manual_sale_discount_amount) || 0,
      manual_sale_discount_percentage: 0, manual_sale_discount_amount: 0,
    });
  }
  function withoutTyped() {
    const changes = { manual_sale_discount_percentage: 0, manual_sale_discount_amount: 0, manual_whole_sale: 0, discount_log: keptLog("picked") };
    if (!state.cart.pricing_rule || state.cart.coupon_code) Object.assign(changes, { additional_discount_percentage: 0, discount_amount: 0 });
    return changes;
  }
  function keptLog(which) {
    let log = state.cart.discount_log;
    if (typeof log === "string") { try { log = JSON.parse(log); } catch (e) { log = []; } }
    return (log || []).filter((entry) => (entry.source === "manual") === (which === "manual"));
  }
  // Prices the sale with the changed discount. If it is refused, the sale goes back to how it
  // was and the window stays open with the reason, so the cashier can correct it.
  async function changeDiscount(changes) {
    const cart = state.cart, modal = state.modal, before = { ...cart };
    if (state.discountSaving) return;
    state.discountSaving = true;
    try {
      Object.assign(cart, changes);
      await price();
      if (modal && state.modal === modal) { state.modal = null; render(); }
    } catch (e) {
      Object.keys(changes).forEach((key) => { cart[key] = before[key]; });
      rsAlert(e.message);
    } finally { state.discountSaving = false; }
  }
  async function applyDiscount() {
    const modal = state.modal;
    if (!modal) return;
    const raw = root.querySelector("#disc-val").value, value = Number(raw), percent = modal.kind !== "$";
    const limit = state.boot.discount_limit;
    const refuse = (message) => { root.querySelector("#disc-err").textContent = message; };
    if (raw === "" || !Number.isFinite(value) || value < 0) return refuse("Enter a discount.");
    if (percent && value > 100) return refuse("A discount can't be more than 100%.");
    // Promotions stay on the sale. Only the typed discount is checked against the role limit.
    if (value > 0 && state.cart.items.some((i) => i.gift_card)) {
      return refuse("Gift cards can't be discounted. Discount the other items one by one, or sell the gift card in a separate sale.");
    }
    if (percent && limit != null && value > limit) return refuse(discountLimitMessage(limit));
    const typed = { percent: percent ? value : 0, amount: percent ? 0 : value };
    const beside = state.cart.pricing_rule && !state.cart.coupon_code;
    const changes = {
      manual_sale_discount_percentage: beside ? typed.percent : 0,
      manual_sale_discount_amount: beside ? typed.amount : 0,
      manual_whole_sale: value > 0 ? 1 : 0,
    };
    if (!beside) Object.assign(changes, { additional_discount_percentage: typed.percent, discount_amount: typed.amount });
    await changeDiscount(changes);
  }
  async function saveNewCustomer() {
    const save = root.querySelector("#cust-save");
    if (save.disabled) return;
    save.disabled = true;
    const hasAddress = val("#c-street") || val("#c-pin"); // the city is filled in beforehand
    const payload = {
      first_name: val("#c-first"),
      last_name: val("#c-last"),
      company_name: val("#c-company"),
      email_id: val("#c-email"),
      mobile_no: val("#c-mobile"),
      customer_group: val("#c-group"),
      street: val("#c-street"),
      city: hasAddress ? val("#c-city") : "",
      state: hasAddress ? val("#c-state") : "",
      pincode: val("#c-pin"),
      country: hasAddress ? val("#c-country") : "",
      note: val("#c-note"),
      pos_profile: state.boot.pos_profile,
    };
    try {
      const created = await call("retail_store.pos.customer.quick_create_customer", payload);
      state.modal = null;
      if (created.existing) await applyCustomer(created.existing, created.existing_name);
      else await applyCustomer(created.customer, created.customer_name);
    } catch (e) { const err = root.querySelector("#cust-err"); if (err) err.textContent = e.message; }
    finally { save.disabled = false; }
  }
  async function applyPromo() {
    const cart = state.cart;
    const input = root.querySelector("#promo-code");
    const coupon = input.value;
    try {
      const priced = await call("retail_store.pos.register.apply_coupon", { cart: cartPayload(), coupon_code: coupon });
      if (state.cart !== cart) return;
      state.priced = priced;
      cart.coupon_code = coupon;
      state.modal = null; render();
    } catch (e) { root.querySelector("#promo-err").textContent = e.message; }
  }

  async function takeMode(btn) {
    if (btn.dataset.off) { showPayNotice(btn.dataset.off); return; }
    if (!(await ensureOpeningCurrent())) return;
    const mode = btn.dataset.mode;
    const amount = Number(state.payAmount || (state.priced && (state.priced.remaining || state.priced.grand_total)) || 0);
    if (state.cardWait || state.cardStarting) { showPayNotice("Finish the card payment first."); return; }
    if (btn.dataset.card === "1") { await startCardPayment(mode, amount); return; }
    if (btn.dataset.cash === "1") {
      const due = await call("retail_store.pos.register.get_cash_due", { grand_total: amount, pos_profile: state.boot.pos_profile });
      state.modal = { type: "cash", mode, due }; render(); return;
    }
    if (btn.dataset.gift === "1") { state.modal = { type: "gift", mode, amount }; render(); return; }
    await submitTender(mode, amount);
  }
  function updateChange() {
    const given = Number(root.querySelector("#cash-given").value || 0);
    const due = state.modal.due.cash_due;
    const change = root.querySelector("#cash-change");
    const confirmBtn = root.querySelector("#cash-confirm");
    if (!given) { change.textContent = ""; if (confirmBtn) confirmBtn.disabled = true; return; }
    if (given + 0.001 < due) {
      change.textContent = "Still owing " + money(due - given) + ". This records a partial cash payment of " + money(given) + ".";
    } else {
      change.textContent = "Change due " + money(Math.max(0, given - due));
    }
    if (confirmBtn) confirmBtn.disabled = false;
  }
  async function confirmCash() {
    const given = Number(root.querySelector("#cash-given").value || 0);
    await submitTender(state.modal.mode, given);
  }
  async function confirmGift() {
    const code = root.querySelector("#gift-code").value;
    const card = await call("retail_store.pos.gift_cards.lookup_gift_card", { code, allow_expired: /expired/i.test(state.modal.mode) ? 1 : 0 });
    const amount = Math.min(state.modal.amount, card.balance);
    await submitTender(state.modal.mode, amount, card.card_code);
  }
  function showPayNotice(message) {
    const box = root.querySelector("#pay-notice");
    if (!box) { rsAlert(message); return; }
    box.hidden = !message;
    box.textContent = message || "";
  }
  function stopCardPoll() {
    if (state.cardTimer) { clearTimeout(state.cardTimer); state.cardTimer = null; }
  }
  async function finishApprovedCard(result) {
    stopCardPoll();
    state.cardWait = null;
    state.cart.payments = result.payments || [];
    state.cart.name = result.name;
    state.payAmount = "";
    state.priced = Object.assign({}, state.priced && state.priced.exchange ? { exchange: state.priced.exchange } : {}, result);
    if (result.settled) await finishSale();
    render();
  }
  const CARD_GRACE_MS = 3000;
  const CARD_FINAL_WAIT_MS = 30000;
  const UNKNOWN_CARD_MESSAGE = "Card timed out";
  function cardTimeoutSeconds(value) {
    const n = Number(value);
    if (Number.isFinite(n) && n > 0) return n;
    const boot = Number(state.boot && state.boot.helcim_timeout_seconds);
    return Number.isFinite(boot) && boot > 0 ? boot : 30;
  }
  function scheduleCardPoll() {
    if (state.cardTimer) clearTimeout(state.cardTimer);
    state.cardTimer = null;
    if (!state.cardWait || state.cardWait.finishing) return;
    const left = state.cardWait.deadline - Date.now();
    state.cardTimer = setTimeout(pollCardOnce, Math.max(0, Math.min(2000, left > 0 ? left : 2000)));
  }
  function endCardWait(message) {
    stopCardPoll();
    state.cardWait = null;
    state.cart.payments = (state.cart.payments || []).filter((pay) => !/helcim/i.test(pay.mode_of_payment || ""));
    render();
    showPayNotice(message);
  }
  function unknownCardStatus(waiting) {
    stopCardPoll();
    state.cardWait = {
      transaction: waiting.transaction, mode: waiting.mode, amount: waiting.amount, unknown: true, timedOut: true, finishing: true
    };
    render();
  }
  // Returns true when the result is definitive and the waiting flow has ended.
  async function handleFinalCardResult(result, waiting) {
    if (state.cardWait !== waiting || !result) return false;
    if (result.status === "Approved") {
      await finishApprovedCard(result);
      return true;
    }
    if (result.status === "Cancelled") {
      endCardWait(result.manual_cancel && result.message ? result.message : "Card payment cancelled. No charge.");
      return true;
    }
    if (result.status === "Declined") {
      endCardWait("Card declined. No charge.");
      return true;
    }
    return false;
  }
  async function finishCardWait(waiting, reason) {
    if (!waiting || state.cardWait !== waiting || waiting.finishing) return;
    waiting.finishing = true;
    stopCardPoll();
    render();
    try {
      let result = null;
      try {
        result = await call("retail_store.pos.helcim.end_card_wait", { transaction: waiting.transaction, reason });
      } catch (e) { result = null; }
      if (state.cardWait !== waiting) return;
      if (reason === "cancel" && (!result || result.status !== "Approved")) {
        await markCardCancelled();
        return;
      }
      if (await handleFinalCardResult(result, waiting)) return;
      unknownCardStatus(waiting);
    } catch (e) {
      unknownCardStatus(waiting);
      showPayNotice(e.message);
    }
  }
  async function handleUnknownCardResult(result, waiting) {
    if (state.cardWait !== waiting) return;
    if (result && result.status === "Approved") {
      await finishApprovedCard(result);
      if (state.page !== "done") showPayNotice("Previous card attempt was approved, payment recorded.");
      return;
    }
    if (result && await handleFinalCardResult(result, waiting)) return;
    waiting.manualCancelAllowed = !!(result && result.manual_cancel_allowed);
    render();
    showPayNotice(UNKNOWN_CARD_MESSAGE);
  }
  async function recheckUnknownCard() {
    const waiting = state.cardWait;
    if (!waiting || !waiting.unknown || waiting.checking) return;
    waiting.checking = true;
    waiting.manualCancelAllowed = false;
    waiting.readerConfirmed = false;
    try {
      const result = await call("retail_store.pos.helcim_manual_cancel.check_unknown_card_payment", {
        transaction: waiting.transaction
      });
      await handleUnknownCardResult(result, waiting);
    } catch (e) {
      if (state.cardWait === waiting) {
        waiting.manualCancelAllowed = false;
        render();
        showPayNotice(UNKNOWN_CARD_MESSAGE + ". " + e.message);
      } else showPayNotice(e.message);
    } finally {
      waiting.checking = false;
    }
  }
  async function cancelCardFromModal() {
    const waiting = state.cardWait;
    if (!waiting || waiting.checking || waiting.cancelling) return;
    if (waiting.timedOut) {
      await markCardCancelled();
      return;
    }
    waiting.cancelling = true;
    paintCardModal();
    await finishCardWait(waiting, "cancel");
  }
  async function sendCardAgain() {
    const waiting = state.cardWait;
    if (!waiting || !waiting.timedOut || waiting.checking) return;
    if (state.boot && state.boot.opening_status && !(await ensureOpeningCurrent())) {
      waiting.error = openingMessage(state.boot.opening_status) || "Could not check the register opening. Try again.";
      paintCardModal();
      paintOpeningLock();
      return;
    }
    waiting.checking = true;
    waiting.resending = true;
    waiting.error = "";
    paintCardModal();
    try {
      const result = await call("retail_store.pos.helcim.resend_card_payment", {
        transaction: waiting.transaction, cart: cartPayload(), amount: waiting.amount
      });
      if (result && result.invoice) state.cart.name = result.invoice;
      if (result && result.status === "Approved") {
        await finishApprovedCard(result);
        return;
      }
      if (!result || !result.transaction || result.retry_blocked) {
        waiting.error = (result && result.message) || "The card was not sent again.";
        return;
      }
      const timeout = cardTimeoutSeconds(result.timeout_seconds);
      state.cardWait = {
        transaction: result.transaction, mode: waiting.mode, amount: waiting.amount,
        deadline: Date.now() + timeout * 1000 + CARD_GRACE_MS, timeoutSeconds: timeout
      };
      render();
      scheduleCardPoll();
    } catch (e) {
      waiting.error = e.message;
    } finally {
      waiting.checking = false;
      waiting.resending = false;
      if (state.cardWait === waiting) paintCardModal();
    }
  }
  async function markCardCancelled() {
    const waiting = state.cardWait;
    if (!waiting || waiting.checking) return;
    waiting.checking = true;
    waiting.cancelling = true;
    waiting.error = "";
    paintCardModal();
    try {
      const result = await call("retail_store.pos.helcim_manual_cancel.mark_card_payment_cancelled", {
        transaction: waiting.transaction
      });
      await handleUnknownCardResult(result, waiting);
    } catch (e) {
      if (state.cardWait === waiting) {
        waiting.manualCancelAllowed = false;
        waiting.cancelling = false;
        waiting.timedOut = true;
        waiting.unknown = true;
        waiting.error = "The card payment was not cancelled. " + e.message;
        render();
      } else showPayNotice(e.message);
    } finally {
      waiting.checking = false;
      waiting.cancelling = false;
      if (state.cardWait === waiting) paintCardModal();
    }
  }
  function cancelCardWait() {
    if (state.cardWait) finishCardWait(state.cardWait, "cancel");
  }
  async function pollCardOnce() {
    const waiting = state.cardWait;
    if (!waiting || waiting.finishing) return;
    let result = null;
    try {
      result = await call("retail_store.pos.helcim.poll_card_payment", { transaction: waiting.transaction, cart: cartPayload() });
    } catch (e) { result = null; }
    if (state.cardWait !== waiting || waiting.finishing) return;
    try {
      if (result && await handleFinalCardResult(result, waiting)) return;
      const serverTimeout = Number(result && result.timeout_seconds);
      if (serverTimeout > waiting.timeoutSeconds) {
        waiting.deadline += (serverTimeout - waiting.timeoutSeconds) * 1000;
        waiting.timeoutSeconds = serverTimeout;
      }
      if (Date.now() >= waiting.deadline) {
        await finishCardWait(waiting, "timeout");
        return;
      }
      scheduleCardPoll();
    } catch (e) {
      unknownCardStatus(waiting);
      showPayNotice(UNKNOWN_CARD_MESSAGE + ". " + e.message);
    }
  }
  async function startCardPayment(mode, amount) {
    if (state.cardStarting || state.cardWait) {
      if (state.cardWait && state.cardWait.unknown) await recheckUnknownCard();
      return;
    }
    state.cardStarting = true;
    try {
      if (!(await ensureOpeningCurrent())) return;
      const started = await call("retail_store.pos.helcim.start_card_payment", { cart: cartPayload(), amount });
      if (started.invoice) state.cart.name = started.invoice;
      if (started.status === "Approved") {
        await finishApprovedCard(started);
        if (started.previous_approved && state.page !== "done") {
          showPayNotice("Previous card attempt was approved, payment recorded.");
        }
        return;
      }
      if (started.retry_blocked || started.status === "Unknown") {
        unknownCardStatus({ transaction: started.transaction, mode });
        return;
      }
      const timeout = cardTimeoutSeconds(started.timeout_seconds);
      if (!started.transaction) {
        render();
        showPayNotice(UNKNOWN_CARD_MESSAGE);
        return;
      }
      state.cardWait = {
        transaction: started.transaction, mode, amount,
        deadline: Date.now() + timeout * 1000 + CARD_GRACE_MS,
        timeoutSeconds: timeout
      };
      render();
      stopCardPoll();
      if (started.status && started.status !== "Pending") {
        const waiting = state.cardWait;
        if (!(await handleFinalCardResult(started, waiting))) await finishCardWait(waiting, "timeout");
        return;
      }
      scheduleCardPoll();
      const cancel = root.querySelector("#card-cancel");
      if (cancel) cancel.onclick = cancelCardWait;
    } catch (e) {
      render();
      showPayNotice(e.message);
    } finally {
      state.cardStarting = false;
    }
  }

  // One payment at a time, so a double click can't record or submit twice.
  let busy = false;
  async function exclusive(fn) {
    if (busy) return;
    busy = true;
    try { await fn(); } catch (e) { rsAlert(e.message); } finally { busy = false; }
  }
  async function submitTender(mode, amount, gift_card) {
    return exclusive(() => recordTender(mode, amount, gift_card));
  }
  async function recordTender(mode, amount, gift_card) {
    if (!(await ensureOpeningCurrent())) return;
    const result = await call("retail_store.pos.register.take_payment", { cart: cartPayload(), tender: { mode_of_payment: mode, amount, gift_card } });
    state.cart.payments = result.payments;
    state.cart.name = result.name;
    state.priced = Object.assign({}, state.priced && state.priced.exchange ? { exchange: state.priced.exchange } : {}, result);
    state.modal = null;
    state.payAmount = "";
    if (result.settled) await finishSale();
    render();
  }
  async function finishSale() {
    if (state.boot && state.boot.opening_status && !(await ensureOpeningCurrent())) return;
    const submitted = await call("retail_store.pos.register.submit_sale", { cart: cartPayload() });
    if (!submitted || Number(submitted.docstatus) !== 1) {
      throw new Error("The sale was not submitted. Stay on Pay and try again.");
    }
    state.completed = {
      invoice: submitted,
      priced: state.priced || {},
      payments: submitted.payments || (state.cart.payments || []).slice(),
      customer: state.cart.customer,
      customer_name: state.cart.customer_name,
      change: Number(submitted.change || 0),
      exchange: submitted.exchange || null,
      title: state.cart.pricing_rule_title || state.cart.coupon_code || "Discount",
    };
    state.modal = null;
    state.page = "done";
    startCompleteCountdown();
  }
  async function refundBy(mode) {
    return exclusive(async () => {
      state.cart.exchange.refund_mode = mode;
      await finishSale();
      render();
    });
  }
  async function takeSpecial(kind) {
    return exclusive(() => takeSpecialNow(kind));
  }
  async function takeSpecialNow(kind) {
    if (!(await ensureOpeningCurrent())) return;
    if (state.cardWait || state.cardStarting) { showPayNotice("Finish the card payment first."); return; }
    if (kind === "account") {
      if (!(await rsConfirm("Put the remaining balance on account?"))) return;
      const submitted = await call("retail_store.pos.register.submit_sale", { cart: cartPayload(), on_account: 1 });
      finishCompletedSale();
      rsAlert("On-account invoice " + submitted.name);
      return;
    }
    if (kind === "credit") {
      const info = await call("retail_store.store_credit.get_till_credit", { customer: state.cart.customer, pos_profile: state.boot.pos_profile });
      await recordTender(info.mode_of_payment, Math.min(info.balance, state.priced.remaining || state.priced.grand_total));
      return;
    }
    if (kind === "loyalty") {
      // PR 22 register: redeem the customer's loyalty points on this sale when it is paid.
      state.cart.redeem_loyalty_points = 1;
      await price();
      rsAlert("Loyalty points will be redeemed on this sale when it is paid.");
      return;
    }
    if (kind === "layaway") {
      if (state.cart.exchange || (state.cart.payments || []).length) { rsAlert("Finish this sale first. A layaway starts without payments or returned items."); return; }
      const answer = await rsPrompt("Layaway deposit amount", "0");
      if (answer === null) return;
      const mode = (state.boot.modes.find((m) => m.is_cash) || state.boot.modes[0] || {}).mode_of_payment;
      const lay = await call("retail_store.pos.layaway.create_layaway", { pos_profile: state.boot.pos_profile, customer: state.cart.customer, items: state.cart.items, deposit: Number(answer || 0), mode_of_payment: mode });
      finishCompletedSale();
      rsAlert("Layaway " + lay.name + " created.");
    }
  }

  // Compact popups for opening, closing and managing cash. Each render creates a
  // new page container, so a new visit opens the popup automatically.
  const cashPopups = new WeakMap();
  let closeExpanded = {};
  let closeExpandedFor = null;

  function cashPopupWrap(body, footer, mode, meta) {
    const title = mode === "open" ? "Open register" : mode === "close" ? "Close register" : "Cash management";
    return '<button type="button" class="rs-btn primary rs-cash-reopen">' + title + '</button>' +
      '<div class="rs-overlay rs-cash-overlay"><div class="rs-modal rs-cash-popup rs-cash-popup-' + mode +
      '" role="dialog" aria-modal="true" aria-label="' + title + '" tabindex="-1">' +
      '<div class="rs-cash-popup-head"><h2>' + title + '</h2>' + (meta || "") + '</div>' +
      '<div class="rs-cash-popup-body">' + body + '</div>' +
      '<div class="rs-cash-popup-foot">' + footer + '</div></div></div>';
  }

  function cashFocusKey(el) {
    if (!el || !el.getAttribute) return null;
    if (el.id) return ["id", el.id];
    for (const attr of ["data-denom", "data-count", "data-card-note", "data-card-ack", "data-close-more"]) {
      if (el.hasAttribute(attr)) return [attr, el.getAttribute(attr)];
    }
    return null;
  }

  function cashVisible(el) {
    return !el.disabled && !el.closest("[hidden]") && el.getClientRects().length > 0;
  }

  function bindCashPopup(box, mode, key, onDismiss) {
    const overlay = box.querySelector(".rs-cash-overlay");
    const dialog = box.querySelector(".rs-cash-popup");
    const reopen = box.querySelector(".rs-cash-reopen");
    const identity = mode + ":" + (key || "");
    let ui = cashPopups.get(box);
    const fresh = !ui || ui.identity !== identity;
    // The caller captures focus before replacing the content.
    const saved = ui && ui.saved;
    if (fresh) {
      ui = { identity: identity, dismissed: false };
      cashPopups.set(box, ui);
    }

    const show = (visible) => {
      ui.dismissed = !visible;
      overlay.hidden = !visible;
      reopen.hidden = visible;
      if (visible) {
        const page = box.closest(".rs-page") || box;
        const notice = page.querySelector(".rs-inline-notice");
        if (notice && !dialog.contains(notice)) dialog.prepend(notice);
        dialog.focus({ preventScroll: true });
      } else {
        const notice = dialog.querySelector(".rs-inline-notice");
        if (notice) box.appendChild(notice);
        if (onDismiss) {
          onDismiss();
          return;
        }
        reopen.focus({ preventScroll: true });
      }
    };
    reopen.onclick = () => show(true);
    box.querySelectorAll("[data-cash-dismiss]").forEach((button) => {
      button.onclick = () => {
        // Commit a count that was typed before the cashier dismissed the popup.
        commitCashDraft(box);
        show(false);
      };
    });
    overlay.hidden = ui.dismissed;
    reopen.hidden = !ui.dismissed;

    dialog.addEventListener("keydown", (e) => {
      if (e.key === "Escape") {
        e.preventDefault();
        e.stopPropagation();
        commitCashDraft(box);
        show(false);
        return;
      }
      if (e.key !== "Tab" || e.defaultPrevented) return;
      const controls = Array.from(dialog.querySelectorAll(
        'button, input, select, textarea, a[href], summary, [tabindex]:not([tabindex="-1"])'
      )).filter(cashVisible);
      if (!controls.length) { e.preventDefault(); return; }
      const first = controls[0], last = controls[controls.length - 1];
      if (e.shiftKey && (document.activeElement === first || document.activeElement === dialog)) {
        e.preventDefault(); last.focus();
      } else if (!e.shiftKey && document.activeElement === last) {
        e.preventDefault(); first.focus();
      }
    });

    if (!ui.dismissed) {
      if (fresh) {
        dialog.focus({ preventScroll: true });
      } else if (saved && saved.focus) {
        const target = Array.from(dialog.querySelectorAll("button, input, select, textarea, a")).find((el) => {
          const k = cashFocusKey(el);
          return k && k[0] === saved.focus[0] && k[1] === saved.focus[1];
        });
        if (target && cashVisible(target)) target.focus({ preventScroll: true });
        else dialog.focus({ preventScroll: true });
      }
    }
    if (saved && saved.cardNotes) {
      dialog.querySelectorAll("[data-card-note]").forEach((el) => {
        if (Object.prototype.hasOwnProperty.call(saved.cardNotes, el.dataset.cardNote)) {
          el.value = saved.cardNotes[el.dataset.cardNote];
        }
      });
    }
    ui.saved = null;
    return ui;
  }

  function saveCashPopup(box) {
    const ui = cashPopups.get(box);
    if (!ui) return;
    const active = document.activeElement;
    const cardNotes = {};
    box.querySelectorAll("[data-card-note]").forEach((el) => {
      if (el.value) cardNotes[el.dataset.cardNote] = el.value;
    });
    ui.saved = {
      focus: active && box.contains(active) ? cashFocusKey(active) : null,
      cardNotes: cardNotes,
    };
  }

  function commitCashDraft(box) {
    const active = document.activeElement;
    if (active && box.contains(active) && active.matches("[data-denom]")) {
      // Cancel hides the popup but keeps the count, as the previous page kept it in memory.
      state.close.counts[active.dataset.denom] = Number(active.value || 0);
      if (typeof active.refreshDenom === "function") active.refreshDenom();
    }
    const note = box.querySelector("#close-note");
    if (note && active === note) state.close.note = note.value;
  }

  function closeItems(key, entries, limit) {
    const expanded = !!closeExpanded[key];
    // Showing one extra item is as compact as showing a button to reveal it.
    if (entries.length <= limit + 1) return entries.join("");
    return entries.map((html, index) => {
      if (expanded || index < limit) return html;
      return html.replace(/^<([a-z0-9]+)/i, '<$1 data-close-extra="' + key + '" hidden');
    }).join("");
  }

  function closeMore(key, count, limit) {
    if (count <= limit + 1) return "";
    const expanded = !!closeExpanded[key];
    return '<button type="button" class="rs-link rs-close-more" data-close-more="' + key +
      '" aria-expanded="' + expanded + '">' +
      (expanded ? "Show less" : "Show " + (count - limit) + " more") + '</button>';
  }

  function bindCloseLists(box) {
    box.querySelectorAll("[data-close-more]").forEach((button) => {
      button.onclick = () => {
        const key = button.dataset.closeMore;
        closeExpanded[key] = !closeExpanded[key];
        const extras = Array.from(box.querySelectorAll("[data-close-extra]")).filter((el) => el.dataset.closeExtra === key);
        extras.forEach((el) => { el.hidden = !closeExpanded[key]; });
        button.setAttribute("aria-expanded", String(closeExpanded[key]));
        box.querySelectorAll("[data-close-preview]").forEach((el) => {
          if (el.dataset.closePreview === key) el.hidden = !!closeExpanded[key];
        });
        button.textContent = closeExpanded[key] ? "Show less" : (button.dataset.moreLabel || "Show " + extras.length + " more");
      };
    });
  }

  function closePaymentRows(ctx) {
    return (ctx.modes || []).filter((m) => String(m.mode_of_payment || "").trim().toLowerCase() !== "exchange clearing");
  }
  function totalExpected(ctx) {
    return closePaymentRows(ctx).reduce((n, m) => n + Math.round((Number(m.expected_amount) || 0) * 100), 0) / 100;
  }

  function cardAcknowledgementView(r, t) {
    if (!t || !t.key) return "";
    if (t.acknowledged) {
      return '<div>Acknowledged by ' + esc(t.acknowledged_by) + ': ' + esc(t.acknowledgement_note) + '</div>';
    }
    if (!r.can_acknowledge_cards) return '<div>A Store Manager must acknowledge this with a note before closing.</div>';
    return '<div class="rs-card-ack"><input type="text" class="form-control" maxlength="1000" data-card-note="' + esc(t.key) +
      '" aria-label="Manager acknowledgement note" placeholder="Manager note (required)"> ' +
      '<button type="button" class="rs-btn" data-card-ack="' + esc(t.key) + '">Acknowledge</button></div>';
  }

  function helcimReconciliationView(r) {
    if (!r || (!r.available && !Number(r.register_total))) return "";
    let html = "<h3>Helcim reconciliation</h3>";
    const offline = (r.card_check_issues || []).filter((i) => i.kind === "unavailable");
    html += closeItems("offline", offline.map((i) =>
      '<div class="rs-banner" role="alert"><strong>' + esc(i.warning) + '</strong>' + cardAcknowledgementView(r, i) + '</div>'
    ), 1) + closeMore("offline", offline.length, 1);
    if (!r.available) html += '<div class="rs-banner" role="status">Helcim transaction records are not available. Check the card reader report.</div>';
    html += "<p>Helcim: " + esc(money(r.helcim_total)) + " · Register: " + esc(money(r.register_total)) + " · Matched: " + esc(r.matched_count || 0) + "</p>";
    let warnings = 0;
    const entries = [];
    for (const t of r.unmatched_transactions || []) {
      warnings++;
      const label = t.warning || (Number(t.amount) < 0 ? "Helcim refund with no matching register payment" : "Charged on Helcim but no matching submitted sale payment");
      entries.push("<li>" + (t.warning ? "<strong>" + esc(label) + "</strong>" : esc(label)) + ": " + esc(money(t.amount)) + " · " + esc(t.transaction_id || t.transaction) +
        (t.invoice ? " · " + esc(t.invoice) : "") + (t.time ? " · " + esc(formatRegisterTime(t.time)) : "") +
        (t.key ? " · " + esc(t.status) + cardAcknowledgementView(r, t) : "") + "</li>");
    }
    for (const p of r.unmatched_payments || []) {
      warnings++;
      entries.push("<li>Register card payment with no matching Helcim transaction: " + esc(money(p.amount)) + " · " + esc(p.invoice) +
        (p.reference_no || p.transaction ? " · " + esc(p.reference_no || p.transaction) : "") + "</li>");
    }
    for (const t of r.unresolved || []) {
      warnings++;
      entries.push("<li>Helcim status unknown (" + esc(t.status) + "): " + esc(money(t.amount)) + " · " + esc(t.transaction) +
        (t.invoice ? " · " + esc(t.invoice) : "") + ". Check the reader.</li>");
    }
    if (warnings) html += '<div class="rs-banner" role="status"><strong>Card reconciliation warnings: ' + warnings + '</strong><ul>' + closeItems("cards", entries, 1) + "</ul>" + closeMore("cards", entries.length, 1) + "</div>";
    else if (r.available && !r.card_check_warning) html += "<p>All Helcim transactions match the register.</p>";
    const manual = r.manual_cancellations || [];
    if (manual.length) {
      const cancellations = manual.map((t) => "<li>" + esc(t.transaction) + " · " + esc(money(t.amount)) +
        (t.invoice ? " · " + esc(t.invoice) : "") + " · " + esc(t.note) +
        " · " + esc(t.user) + " · " + esc(formatRegisterTime(t.time)) +
        (t.status && t.status !== "Cancelled" ? " · Current status: " + esc(t.status) : "") + "</li>");
      html += '<div id="close-manual-cancellations"><h4>Manually cancelled card attempts (' + manual.length + ')</h4><ul>' +
        closeItems("manual", cancellations, 0) + "</ul>" + closeMore("manual", cancellations.length, 0) + "</div>";
    }
    return html;
  }

  async function loadOpenClose() {
    const box = root.querySelector("#open-close");
    if (!box) return;
    if (state.boot.choose_register) {
      box.innerHTML = registerPicker();
      box.querySelectorAll("[data-register]").forEach((b) => b.onclick = () => pickRegister(b.dataset.register));
      return;
    }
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
    saveCashPopup(box);
    if (ctx.mode === "open") {
      box.innerHTML = cashPopupWrap(
        `<p class="rs-cash-popup-intro">Count the opening float, then open the register.</p>
        <div class="rs-cash-running"><span>Opening float</span><strong id="open-total">${money(denomTotal(ctx.denominations))}</strong></div>
        <div class="rs-cash-errors"></div>
        ${denomTable(ctx.denominations)}`,
        (state.boot.can_change_register ? '<button type="button" class="rs-btn" id="open-change-register">Change register</button>' : '') +
        '<button type="button" class="rs-btn" data-cash-dismiss>Cancel</button>' +
        '<button class="rs-btn primary" id="do-open">Open register</button>',
        "open", '<span class="rs-cash-popup-meta">' + esc(ctx.pos_profile || "") + '</span>');
      bindCashPopup(box, "open", ctx.pos_profile);
      bindDenom(ctx, "open");
      const change = root.querySelector("#open-change-register");
      if (change) change.onclick = changeRegister;
      root.querySelector("#do-open").onclick = async () => {
        const cash = (ctx.modes || []).find((m) => m.is_cash);
        const amounts = {};
        if (cash) amounts[cash.mode_of_payment] = denomTotal(ctx.denominations);
        let opened = null;
        try {
          opened = await call("retail_store.pos.cash.open_register", {
            pos_profile: ctx.pos_profile, company: ctx.company, cash_amounts: amounts,
            ...slipDetails(ctx, "open"),
          });
          updateRegisterMenu(true);
          // Go to selling, not to the closing count this page shows for an open register.
          const url = new URL(location.href);
          if (url.searchParams.get("view") === "open") {
            url.searchParams.delete("view");
            history.replaceState(null, "", url.pathname + url.search + url.hash);
          }
          if (!state.cardWait) state.page = "sell";
          await boot();
        } catch (e) {
          const err = document.createElement("p");
          err.className = "rs-error";
          err.textContent = e.message || "The register could not be opened.";
          (box.querySelector(".rs-cash-errors") || box).prepend(err);
        }
        if (opened) {
          await showRegisterSlip({ pos_profile: ctx.pos_profile, kind: "Opening", entry: opened.name || null });
        }
      };
      return;
    }
    state.close.ctx = ctx;
    if (closeExpandedFor !== ctx.pos_opening_entry) {
      closeExpanded = {};
      closeExpandedFor = ctx.pos_opening_entry;
    }
    const payments = closePaymentRows(ctx);
    const blind = !!ctx.blind_cash_count;
    const paymentRows = payments.map((m) => {
            const counted = m.is_cash ? cashCounted(ctx) : (m.system_tracked ? m.expected_amount : (state.close.counted[m.mode_of_payment] ?? ""));
            const diff = m.system_tracked ? "-" : ((Number(counted) || 0) - Number(m.expected_amount)).toFixed(2);
            if (blind) return '<tr><td>' + esc(m.mode_of_payment) + '</td><td>' +
              (m.is_cash || m.system_tracked ? money(counted) : '<input data-count="' + esc(m.mode_of_payment) + '" value="' + esc(counted) + '">') +
              '</td></tr>';
            return `<tr>
              <td>${esc(m.mode_of_payment)}</td>
              <td>${money(m.expected_amount)}</td>
              <td>${m.is_cash || m.system_tracked ? money(counted) : `<input data-count="${esc(m.mode_of_payment)}" value="${esc(counted)}">`}</td>
              <td>${diff}</td>
            </tr>`;});
    const discounts = ctx.discounts_by_cashier || [];
    const discountRows = discounts.map((d) => `<tr><td>${esc(d.cashier_name || d.cashier)}</td><td>${esc(d.discounted_sales)}</td><td>${money(d.manual_total || 0)}</td><td>${money(d.promo_total || 0)}</td><td>${money(d.discount_total)}</td></tr>`);
    const cashMode = payments.find((m) => m.is_cash);
    const closeMeta = `<div class="rs-cash-popup-meta" title="Close your register to finalize payments and sales for the day.">
      <span>Outlet: ${esc(ctx.outlet)}</span><span>Register: ${esc(ctx.register)}</span>
      <span>Closure #: ${esc(ctx.closure_number)}</span><span>Opened: ${esc(formatRegisterTime(ctx.opening_time))}</span></div>`;
    let closeBody = `
      <div class="rs-close-layout">
        <section class="rs-close-cash">
          <div class="rs-close-section-head"><h3>Count cash</h3><span class="rs-cash-muted">Enter the amount from the till.</span></div>
          <div class="rs-toggle">
            <button id="cash-total-mode" class="${state.close.cashMode === "total" ? "active" : ""}">Enter cash total only</button>
            <button id="cash-denom-mode" class="${state.close.cashMode === "denom" ? "active" : ""}">Count cash by denomination</button>
          </div>
          ${state.close.cashMode === "denom" ? denomTable(ctx.denominations) : '<p><input id="cash-total-only" type="number" inputmode="decimal" step="0.01" aria-label="Cash total" value="' + esc(state.close.cashTotal) + '"></p>'}
          <div class="rs-cash-running"><strong>1 - CASH TOTAL</strong><strong id="cash-run">${money(cashCounted(ctx))}</strong></div>
          ${cashMode && !blind ? '<p class="rs-close-cash-compare">Expected <strong>' + money(cashMode.expected_amount) + '</strong> · Difference <strong id="cash-run-diff">' + ((Number(cashCounted(ctx)) || 0) - Number(cashMode.expected_amount)).toFixed(2) + '</strong></p>' : ""}
        </section>
        <section class="rs-close-summary">
          <div class="rs-close-section-head"><h3>Payments summary</h3>
            <span class="rs-cash-muted rs-close-help" title="${esc("Balance your register by entering the amount counted from the till and other payment terminals into the empty fields here. " + (ctx.expected_help || ""))}">Enter till and terminal amounts</span></div>
          <table class="rs-table rs-close-payments">
            <thead><tr><th>Payment types</th>${blind ? "" : "<th>Expected ($)</th>"}<th>Counted ($)</th>${blind ? "" : "<th>Differences ($)</th>"}</tr></thead>
            <tbody>
              ${closeItems("payments", paymentRows, 4)}
              <tr><td>Totals</td>${blind ? "" : '<td>' + money(ctx.expected_total != null ? ctx.expected_total : totalExpected(ctx)) + '</td>'}<td>${money(totalCounted(ctx))}</td>${blind ? "" : "<td></td>"}</tr>
            </tbody>
          </table>
          ${closeMore("payments", paymentRows.length, 4)}
          ${ctx.exchange_clearing_warning ? '<div class="rs-banner" role="status">' + esc(ctx.exchange_clearing_warning) + '</div>' : ""}
          <div class="rs-close-inline"><strong>Returns and exchanges</strong>
            <span>Returns: ${esc(ctx.returns_count || 0)}${blind ? "" : " · " + money(ctx.returns_total || 0)}</span>
            <span>Exchanges: ${esc(ctx.exchanges_count || 0)}${blind ? "" : " · " + money(ctx.exchanges_total || 0)}</span></div>
          ${helcimReconciliationView(ctx.helcim_reconciliation)}
          <div class="rs-close-review">
            <h3>Closing summary</h3>
            <table class="rs-table" id="close-discounts">
              <thead><tr><th>Discounts by cashier</th><th>Discounted sales</th><th>Manual</th><th>Promotions</th><th>Total discounts</th></tr></thead>
              <tbody>
                ${closeItems("discounts", discountRows, 1) || '<tr><td colspan="5">No discounts this session.</td></tr>'}
              </tbody>
            </table>
            ${closeMore("discounts", discountRows.length, 1)}
            ${openPriceCloseView(ctx)}
          </div>
        </section>
      </div>`;
    if (openingLocked()) closeBody = '<div class="rs-banner rs-opening-banner" role="alert">' + esc(openingMessage(state.boot.opening_status)) + '</div>' + closeBody;
    box.innerHTML = cashPopupWrap(closeBody,
      `<div class="rs-close-note"><label for="close-note">Note</label>
        <textarea id="close-note" rows="1" placeholder="Type to add a register closure note">${esc(state.close.note)}</textarea></div>
       <button type="button" class="rs-btn" data-cash-dismiss>Cancel</button>
       <button class="rs-btn primary" id="do-close"${ctx.helcim_reconciliation && ctx.helcim_reconciliation.card_close_blocked ? ' disabled' : ''}>Close register</button>`,
      "close", closeMeta);
    bindDenom(ctx, "close");
    bindCloseLists(box);
    bindCashPopup(box, "close", ctx.pos_opening_entry);
    box.querySelectorAll("[data-card-ack]").forEach((button) => {
      button.onclick = async () => {
        const key = button.dataset.cardAck;
        const input = Array.from(box.querySelectorAll("[data-card-note]")).find((el) => el.dataset.cardNote === key);
        const value = input ? input.value.trim() : "";
        if (!value) { rsAlert("Enter a note to acknowledge this card warning."); return; }
        button.disabled = true;
        try {
          await call("retail_store.pos.helcim_close_check.acknowledge_close_card", {
            pos_opening_entry: ctx.pos_opening_entry, issue: key, note: value,
          });
          await loadOpenClose();
        } finally {
          button.disabled = false;
        }
      };
    });
    const tmode = root.querySelector("#cash-total-mode"); if (tmode) tmode.onclick = () => { state.close.cashMode = "total"; loadOpenClose(); };
    const dmode = root.querySelector("#cash-denom-mode"); if (dmode) dmode.onclick = () => { state.close.cashMode = "denom"; loadOpenClose(); };
    const totalOnly = root.querySelector("#cash-total-only"); if (totalOnly) totalOnly.oninput = () => { state.close.cashTotal = totalOnly.value; loadOpenClose(); };
    root.querySelectorAll("[data-count]").forEach((inp) => inp.onchange = () => { state.close.counted[inp.dataset.count] = inp.value; loadOpenClose(); });
    const note = root.querySelector("#close-note"); if (note) note.onchange = () => { state.close.note = note.value; };
    root.querySelector("#do-close").onclick = async () => {
      const parkedNow = readParked();
      if (parkedNow.length) {
        const lines = parkedNow.map((p) => (p.park_note || "No note") + " " + money(p.grand_total || 0)).join("; ");
        if (!(await rsConfirm(parkedNow.length + " parked sale(s) in this browser will be deleted when this register closes: " + lines))) return;
      }
      const cash = (ctx.modes || []).find((m) => m.is_cash);
      const cash_amounts = {};
      if (cash) cash_amounts[cash.mode_of_payment] = cashCounted(ctx);
      const other = {};
      closePaymentRows(ctx).forEach((m) => { if (!m.is_cash) { const value = m.system_tracked ? m.expected_amount : (state.close.counted[m.mode_of_payment] || m.expected_amount); if (!blind || value != null) other[m.mode_of_payment] = value; } });
      let closed;
      try {
        closed = await call("retail_store.pos.cash.close_register", {
          pos_opening_entry: ctx.pos_opening_entry, cash_amounts, other_amounts: other, notes: state.close.note,
          ...slipDetails(ctx, "close"),
        });
      } catch (e) {
        // The final check may have found a new approval or lost contact with Helcim.
        if (ctx.helcim_reconciliation && ctx.helcim_reconciliation.available) await loadOpenClose();
        throw e;
      }
      forgetRegister();
      writeParked([]); state.boot.shift = null; state.page = "open";
      updateRegisterMenu(false);
      const submittedCount = blind || (closed && closed.blind_cash_count) ? {
        counted: closed && closed.counted_cash != null ? closed.counted_cash : (cash ? cash_amounts[cash.mode_of_payment] : 0)
      } : null;
      if (submittedCount) {
        const dialog = box.querySelector(".rs-cash-popup-body");
        if (dialog) dialog.innerHTML = countSubmittedView(submittedCount.counted);
      }
      try {
        await boot();
      } finally {
        if (submittedCount) {
          const confirmation = document.createElement("div");
          confirmation.innerHTML = countSubmittedView(submittedCount.counted);
          const header = root.querySelector(":scope > .rs-register-head");
          if (header) header.after(confirmation.firstElementChild);
          else root.prepend(confirmation.firstElementChild);
        }
        await showRegisterSlip({
          pos_profile: ctx.pos_profile || state.boot.pos_profile,
          ...(closed && closed.pos_closing_entry ? { kind: "Closing", entry: closed.pos_closing_entry } : {}),
        }, submittedCount);
      }
    };
  }

  function openPriceCloseView(ctx) {
    const groups = ctx.open_price_sales || [];
    const body = groups.map((g) =>
      '<div class="rs-open-price-group"><h5>' + esc(g.cashier_name || g.cashier) + '</h5>' +
      '<div class="rs-open-price-scroll"><table class="rs-table">' +
      '<thead><tr><th>Invoice</th><th>Time</th><th>Item</th><th>Qty</th><th>Price typed</th><th>Line total</th></tr></thead><tbody>' +
      (g.lines || []).map((l) =>
        '<tr><td>' + esc(l.invoice) + '</td><td>' + esc(formatInvoiceTime(l)) + '</td><td>' +
        esc(l.item_name || l.item_code) + '</td><td>' + esc(l.qty) + '</td><td>' + money(l.price) +
        '</td><td>' + money(l.amount) + '</td></tr>'
      ).join("") +
      '</tbody><tfoot><tr><th colspan="5">' + esc(g.count) + ' open-price ' +
      (Number(g.count) === 1 ? 'line' : 'lines') + '</th><th>' + money(g.total) +
      '</th></tr></tfoot></table></div></div>'
    ).join("");
    if (!groups.length) return '<section id="close-open-prices"><div class="rs-close-inline"><h4>Misc / open-price sales</h4><span>No misc / open-price sales this session.</span></div></section>';
    const count = groups.reduce((n, g) => n + Number(g.count || 0), 0);
    const total = groups.reduce((n, g) => n + Number(g.total || 0), 0);
    const firstGroup = groups.find((g) => (g.lines || []).length);
    const first = firstGroup && firstGroup.lines[0];
    const expanded = !!closeExpanded["open-prices"];
    const preview = first ? '<div class="rs-close-inline rs-cash-muted" data-close-preview="open-prices"' + (expanded ? " hidden" : "") + '>' +
      esc(firstGroup.cashier_name || firstGroup.cashier) + ' · ' + esc(first.invoice) + ' · ' +
      esc(first.item_name || first.item_code) + ' · ' + esc(first.qty) + ' × ' + money(first.price) + '</div>' : "";
    return '<section id="close-open-prices"><div class="rs-close-inline"><h4>Misc / open-price sales</h4>' +
      '<span>' + esc(count) + (count === 1 ? ' line · ' : ' lines · ') + money(total) + '</span>' +
      '<button type="button" class="rs-link rs-close-more" data-close-more="open-prices" data-more-label="Show details" aria-expanded="' + expanded + '">' +
      (expanded ? "Show less" : "Show details") + '</button></div>' + preview +
      '<div data-close-extra="open-prices"' + (expanded ? "" : " hidden") + '>' + body + '</div></section>';
  }

  function denomTable(denoms) {
    const visible = (denoms || []).filter((d) => Number(d.value) >= 0.05);
    // The server identifies coins and bills; retain any other denomination types too.
    const groups = [];
    visible.forEach((d) => {
      const kind = d.kind || "other";
      let group = groups.find((g) => g.kind === kind);
      if (!group) {
        group = { kind: kind, rows: [] };
        groups.push(group);
      }
      group.rows.push(d);
    });
    return '<div class="rs-denom-groups">' + groups.map((g) =>
      '<section class="rs-denom-group"><h3>' + (g.kind === "coin" ? "Coins" : g.kind === "bill" ? "Bills" : "Other") + '</h3>' +
      g.rows.map((d) => {
        const amount = money((state.close.counts[d.key] || 0) * d.value);
        return '<div class="rs-denom-row" title="' + esc(d.label + ": " + amount) + '">' +
          '<span class="rs-denom-label">' + esc(d.label) + '</span>' +
          '<input data-denom="' + esc(d.key) + '" type="number" inputmode="numeric" min="0" aria-label="' + esc(d.label) + ' quantity" value="' + esc(state.close.counts[d.key] || 0) + '">' +
          '<span class="rs-denom-amount">' + amount + '</span></div>';
      }).join("") + '</section>'
    ).join("") + '</div>';
  }
  function bindSelectAll(inp) {
    let selectOnRelease = false;
    inp.addEventListener("pointerdown", () => { selectOnRelease = document.activeElement !== inp; });
    inp.addEventListener("focus", () => inp.select());
    inp.addEventListener("mouseup", (e) => {
      if (!selectOnRelease) return;
      selectOnRelease = false;
      e.preventDefault();
      inp.select();
    });
    inp.addEventListener("blur", () => { selectOnRelease = false; });
  }
  function bindDenom(ctx, which) {
    const box = root.querySelector("#open-close") || root;
    box.querySelectorAll("[data-denom]").forEach((inp) => {
      const row = inp.closest(".rs-denom-row");
      const denom = ctx.denominations.find((d) => d.key === inp.dataset.denom) || {};
      inp.refreshDenom = () => {
        const amount = money((state.close.counts[inp.dataset.denom] || 0) * denom.value);
        row.querySelector(".rs-denom-amount").textContent = amount;
        row.title = denom.label + ": " + amount;
        if (which === "open") {
          const tot = root.querySelector("#open-total"); if (tot) tot.textContent = money(denomTotal(ctx.denominations));
        } else {
          const cash = root.querySelector("#cash-run"); if (cash) cash.textContent = money(cashCounted(ctx));
          const mode = closePaymentRows(ctx).find((m) => m.is_cash);
          const diff = root.querySelector("#cash-run-diff");
          if (diff && mode) diff.textContent = ((Number(cashCounted(ctx)) || 0) - Number(mode.expected_amount)).toFixed(2);
        }
      };
      inp.onchange = () => {
        state.close.counts[inp.dataset.denom] = Number(inp.value || 0);
        if (which === "open") inp.refreshDenom();
        else loadOpenClose();
      };
      // Update the displayed running total while typing. Closing still rechecks the server on change.
      inp.oninput = () => {
        const key = inp.dataset.denom;
        const existed = Object.prototype.hasOwnProperty.call(state.close.counts, key);
        const previous = state.close.counts[key];
        state.close.counts[key] = Number(inp.value || 0);
        inp.refreshDenom();
        if (which === "close") {
          if (existed) state.close.counts[key] = previous;
          else delete state.close.counts[key];
        }
      };
      bindSelectAll(inp);
      inp.onkeydown = (e) => {
        if (e.isComposing || e.ctrlKey || e.metaKey || e.altKey) return;
        if (e.key !== "Enter" && e.key !== "Tab") return;
        const fields = Array.from(box.querySelectorAll("[data-denom]"));
        const backward = e.key === "Tab" && e.shiftKey;
        let next = fields[fields.indexOf(inp) + (backward ? -1 : 1)];
        if (!next && e.key === "Enter") {
          next = which === "open" ? box.querySelector("#do-open") :
            (Array.from(box.querySelectorAll("[data-count]")).find(cashVisible) || box.querySelector("#close-note"));
        }
        if (!next) return;
        e.preventDefault();
        next.focus({ preventScroll: true });
      };
    });
    box.querySelectorAll("#cash-total-only, [data-count]").forEach((inp) => {
      if (inp.hasAttribute("data-count")) inp.setAttribute("inputmode", "decimal");
      bindSelectAll(inp);
      inp.addEventListener("keydown", (e) => {
        if (e.key !== "Enter" || e.isComposing) return;
        e.preventDefault();
        const fields = Array.from(box.querySelectorAll("#cash-total-only, [data-count], #close-note")).filter(cashVisible);
        const next = fields[fields.indexOf(inp) + 1];
        if (next) next.focus({ preventScroll: true });
      });
    });
  }
  function denomTotal(denoms) {
    return (denoms || []).filter((d) => Number(d.value) >= 0.05).reduce((n, d) => n + (Number(state.close.counts[d.key]) || 0) * d.value, 0);
  }
  function cashCounted(ctx) {
    if (state.close.cashMode === "total") return Number(state.close.cashTotal || 0);
    return denomTotal(ctx.denominations);
  }
  function totalCounted(ctx) {
    return closePaymentRows(ctx).reduce((n, m) => n + (m.is_cash ? cashCounted(ctx) : Number(m.system_tracked ? m.expected_amount : (state.close.counted[m.mode_of_payment] || 0))), 0);
  }

  let cashRefreshSequence = 0;
  let cashSaving = false;
  let cashToastTimer = null;

  // Opening and closing slips for an 80 mm receipt printer.
  function slipDetails(ctx, which) {
    if (!(ctx.modes || []).some((m) => m.is_cash)) return {};
    if (which === "close" && state.close.cashMode !== "denom") return {};
    const denominations = (ctx.denominations || []).filter((d) => Number(d.value) >= 0.05);
    if (!denominations.length) return {};
    const details = {};
    denominations.forEach((d) => { details[d.key] = Number(state.close.counts[d.key] || 0); });
    return { denomination_details: details };
  }

  function countSubmittedView(counted) {
    return '<div class="rs-banner rs-count-submitted" role="status"><strong>Count submitted</strong> · Counted total: ' + esc(money(counted)) + '</div>';
  }

  async function showRegisterSlip(args, submittedCount) {
    try {
      const slip = await call("retail_store.pos.register_slip.get_slip", args);
      if (!slip) {
        rsAlert("There is no opening or closing slip to reprint for this register.");
        return;
      }
      renderRegisterSlip(slip, submittedCount);
    } catch (e) {
      // call() already displays the error. Opening or closing itself is not undone.
    }
  }

  function renderRegisterSlip(slip, submittedCount) {
    const old = document.getElementById("rs-register-slip-host");
    if (old) old.remove();
    const previousFocus = document.activeElement;
    const fmt = (value) => (Number(value) || 0).toLocaleString("en-CA", {
      style: "currency", currency: slip.currency || (state.boot && state.boot.currency) || "CAD",
    });
    const line = (label, value, cls) => '<div class="rs-slip-line ' + (cls || "") + '"><span>' + esc(label) + '</span><span>' + esc(value) + '</span></div>';
    const closing = slip.kind === "Closing";
    let body = '<header class="rs-slip-store"><strong>' + esc(slip.store) + '</strong>' +
      (slip.company && slip.company !== slip.store ? '<div>' + esc(slip.company) + '</div>' : '') +
      (slip.address || []).map((a) => '<div>' + esc(a) + '</div>').join("") + '</header>' +
      '<h3>' + (closing ? "Register closing slip" : "Register opening slip") + '</h3>' +
      line("Register", slip.register || "") +
      line("Store", slip.store || "") +
      line("Cashier", slip.cashier || "") +
      line("Date and time", slip.time || "") +
      (closing ? line("Closing entry", slip.closing || "") + line("Opening entry", slip.opening || "") :
        line("Opening entry", slip.opening || "")) +
      '<h3>Cash count</h3>';
    if (slip.has_denominations) {
      const counted = (slip.denominations || []).filter((d) => Number(d.count));
      body += counted.length ? counted.map((d) => line(d.label + " × " + d.count, fmt(d.amount))).join("") :
        '<div>No coins or bills counted.</div>';
    } else {
      body += '<div>Total entered without a denomination breakdown.</div>';
    }
    if (!closing) {
      body += line("Opening float", fmt(slip.counted), "rs-slip-total");
    } else if (slip.blind_cash_count) {
      body += line("Counted cash", fmt(slip.counted), "rs-slip-total") +
        '<h3>Payments</h3>' +
        '<table class="rs-slip-payments"><thead><tr><th>Method</th><th>Counted</th></tr></thead><tbody>' +
        (slip.payments || []).map((p) => '<tr><td>' + esc(p.mode_of_payment) + '</td><td>' + esc(fmt(p.counted)) + '</td></tr>').join("") +
        '</tbody></table>';
      body += '<div class="rs-slip-signature">Cashier signature</div><div class="rs-slip-signature">Manager signature</div>';
    } else {
      const difference = Number(slip.difference) || 0;
      const diffText = difference === 0 ? fmt(0) : fmt(Math.abs(difference)) + (difference < 0 ? " short" : " over");
      body += line("Expected cash", fmt(slip.expected)) +
        line("Counted cash", fmt(slip.counted)) +
        line("Difference", diffText, "rs-slip-total") +
        '<h3>Payments</h3>' +
        '<table class="rs-slip-payments"><thead><tr><th>Method</th><th>Expected</th><th>Counted</th></tr></thead><tbody>' +
        (slip.payments || []).map((p) => '<tr><td>' + esc(p.mode_of_payment) + '</td><td>' + esc(fmt(p.expected)) +
          '</td><td>' + esc(fmt(p.counted)) + '</td></tr>').join("") +
        '</tbody></table><h3>Cash movements</h3>' +
        line("Cash in", fmt(slip.cash_in)) + line("Cash out", fmt(slip.cash_out));
      if (slip.note) body += '<div class="rs-slip-note"><strong>Note:</strong> ' + esc(slip.note) + '</div>';
      body += '<div class="rs-slip-signature">Cashier signature</div><div class="rs-slip-signature">Manager signature</div>';
    }

    const host = document.createElement("div");
    host.id = "rs-register-slip-host";
    host.className = "rs-slip-host rs-overlay";
    host.innerHTML = '<div class="rs-slip-dialog" role="dialog" aria-modal="true" aria-label="' +
      (closing ? "Register closing slip" : "Register opening slip") + '" tabindex="-1">' +
      (submittedCount ? countSubmittedView(submittedCount.counted).replace('class="rs-banner', 'id="rs-count-submitted" class="rs-banner') : '') +
      '<div class="rs-slip-preview"><article class="rs-register-slip">' + body + '</article></div>' +
      '<div class="rs-slip-actions"><button type="button" class="rs-btn primary" id="rs-slip-print">Print</button>' +
      '<button type="button" class="rs-btn" id="rs-slip-close">Close</button></div></div>';
    document.body.appendChild(host);
    const close = () => {
      host.remove();
      document.body.classList.remove("rs-printing-register-slip");
      if (previousFocus && previousFocus.isConnected && !previousFocus.closest("[hidden]")) {
        previousFocus.focus({ preventScroll: true });
      } else {
        const underlying = root.querySelector(".rs-cash-overlay:not([hidden]) .rs-cash-popup");
        if (underlying) underlying.focus({ preventScroll: true });
      }
    };
    host.querySelector("#rs-slip-close").onclick = close;
    host.querySelector("#rs-slip-print").onclick = () => {
      document.body.classList.add("rs-printing-register-slip");
      try { window.print(); }
      finally { document.body.classList.remove("rs-printing-register-slip"); }
    };
    host.addEventListener("keydown", (e) => {
      e.stopPropagation();
      if (e.key === "Escape") { e.preventDefault(); close(); return; }
      if (e.key === "Tab") {
        const buttons = Array.from(host.querySelectorAll("button"));
        const first = buttons[0], last = buttons[buttons.length - 1];
        if (e.shiftKey && (document.activeElement === first || !buttons.includes(document.activeElement))) {
          e.preventDefault(); last.focus();
        } else if (!e.shiftKey && (document.activeElement === last || !buttons.includes(document.activeElement))) {
          e.preventDefault(); first.focus();
        }
      }
    });
    host.querySelector("#rs-slip-print").focus({ preventScroll: true });
  }

  function addReprintButton(head) {
    if (!head || !state.boot || !state.boot.pos_profile) return;
    const button = document.createElement("button");
    button.type = "button";
    button.className = "rs-link";
    button.id = "reprint-register-slip";
    button.textContent = "Reprint last slip";
    button.onclick = () => showRegisterSlip({ pos_profile: state.boot.pos_profile });
    head.appendChild(button);
  }

  function showCashToast(message) {
    const previous = document.getElementById("rs-cash-toast");
    if (previous) previous.remove();
    clearTimeout(cashToastTimer);
    const toast = document.createElement("div");
    toast.id = "rs-cash-toast";
    toast.className = "rs-toast rs-cash-toast";
    toast.setAttribute("role", "status");
    toast.setAttribute("aria-live", "polite");
    toast.textContent = message;
    document.body.appendChild(toast);
    cashToastTimer = setTimeout(() => toast.remove(), 4000);
  }

  async function loadCash(dismissEmbedded) {
    const box = root.querySelector("#cash-box");
    if (!box) return;
    if (!state.boot.shift) {
      box.innerHTML = '<section class="rs-cash-card"><dl class="rs-cash-header"><div><dt>Register</dt><dd>' + esc(state.boot.pos_profile || "—") +
        '</dd></div><div><dt>Open shift</dt><dd>No open shift</dd></div><div><dt>Cashier</dt><dd>' + esc(state.boot.full_name || state.boot.user || "—") +
        '</dd></div></dl><p>Open the register before managing cash. <a href="/register?view=open">Open register</a></p></section>';
      mountCashManagement(box, dismissEmbedded);
      return;
    }
    const opening = state.boot.shift.name;
    let ctx;
    try {
      ctx = await call("retail_store.pos.till_cash.get_web_cash_management", { pos_opening_entry: opening });
    } catch (e) {
      box.innerHTML = '<section class="rs-cash-card"><p class="rs-error">' + esc(e.message || "Cash management could not be loaded.") + '</p><button type="button" class="rs-link" id="cash-retry">Try again</button></section>';
      box.querySelector("#cash-retry").onclick = () => loadCash(dismissEmbedded);
      mountCashManagement(box, dismissEmbedded);
      return;
    }

    box.innerHTML = [
      '<section class="rs-cash-card"><dl class="rs-cash-header">',
      '<div><dt>Register</dt><dd>' + esc(ctx.pos_profile) + '</dd></div>',
      '<div><dt>Open shift</dt><dd>' + esc(ctx.pos_opening_entry) + (ctx.opening_time ? '<small>Opened ' + esc(formatRegisterTime(ctx.opening_time)) + '</small>' : '') + '</dd></div>',
      '<div><dt>Cashier</dt><dd>' + esc(ctx.cashier_name || ctx.cashier) + (ctx.opened_by && ctx.opened_by !== ctx.cashier ? '<small>Shift opened by ' + esc(ctx.opened_by_name || ctx.opened_by) + '</small>' : '') + '</dd></div>',
      '</dl></section>',
      '<section class="rs-cash-card rs-cash-mapping-warning" id="cash-mapping-warning" role="alert" hidden></section>',
      '<div class="rs-cash-layout">',
      '<section class="rs-cash-card rs-cash-entry"><h2>Record cash movement</h2>',
      '<form id="cash-form" novalidate>',
      '<div class="rs-cash-directions" role="group" aria-label="Cash movement type">',
      '<button type="button" class="rs-cash-direction rs-cash-in" data-cash-direction="In" aria-pressed="true"><span aria-hidden="true">+</span> Cash in</button>',
      '<button type="button" class="rs-cash-direction rs-cash-out" data-cash-direction="Out" aria-pressed="false"><span aria-hidden="true">−</span> Cash out</button>',
      '</div><div class="rs-cash-fields">',
      '<div class="rs-cash-field rs-cash-amount-field"><label for="cash-amt">Amount</label>',
      '<div class="rs-cash-amount"><span aria-hidden="true">$</span><input id="cash-amt" type="number" inputmode="decimal" min="0.01" step="0.01" placeholder="0.00" required aria-describedby="cash-amt-error"></div>',
      '<div class="rs-error" id="cash-amt-error" role="alert" hidden></div></div>',
      '<div class="rs-cash-field"><label for="cash-reason">Reason</label>',
      '<select id="cash-reason" required aria-describedby="cash-reason-error"></select>',
      '<div class="rs-error" id="cash-reason-error" role="alert" hidden></div></div>',
      '</div><div class="rs-cash-note-row"><div class="rs-cash-field"><label for="cash-note" id="cash-note-label">Note (optional)</label>',
      '<input id="cash-note" type="text" placeholder="Add a note" aria-describedby="cash-note-error">',
      '<div class="rs-error" id="cash-note-error" role="alert" hidden></div></div>',
      '</div>',
      '<div class="rs-cash-extra" id="cash-receipt-field" hidden>',
      '<div class="rs-cash-help" id="cash-note-help">Add a note or attach a receipt for this cash movement.</div>',
      '<label for="cash-receipt">Receipt attachment</label>',
      '<input id="cash-receipt" type="file" accept=".pdf,.png,.jpg,.jpeg,.webp,application/pdf,image/png,image/jpeg,image/webp" aria-describedby="cash-note-help cash-receipt-error">',
      '<div class="rs-error" id="cash-receipt-error" role="alert" hidden></div></div>',
      '<div class="rs-cash-extra rs-cash-account-field" id="cash-account-field" hidden>',
      '<p id="cash-account-message" role="status"></p>',
      '<div id="cash-account-picker" hidden><label for="cash-contra">Contra account for this movement</label>',
      '<select id="cash-contra" aria-describedby="cash-account-message cash-contra-error"><option value="">Choose an account</option></select>',
      '<div class="rs-error" id="cash-contra-error" role="alert" hidden></div></div></div>',
      '<div class="rs-error rs-cash-submit-error" id="cash-submit-error" role="alert" hidden></div>',
      '<div class="rs-cash-actions"><button type="submit" class="rs-btn primary" id="cash-save">Record</button></div>',
      '</form></section>',
      '<section class="rs-cash-card rs-cash-summary" id="cash-summary" aria-label="Cash drawer summary"></section>',
      '</div><section class="rs-cash-card" id="cash-movements"></section>'
    ].join("");

    const find = (selector) => box.querySelector(selector);
    const form = find("#cash-form");
    const amount = find("#cash-amt");
    const reason = find("#cash-reason");
    const note = find("#cash-note");
    const save = find("#cash-save");
    const receipt = find("#cash-receipt");
    const contra = find("#cash-contra");
    const submitError = find("#cash-submit-error");
    const directionName = () => direction === "In" ? "Cash in" : "Cash out";
    const needsReceipt = (r) => !!(r && (Number(r.requires_note_or_receipt) || r.name === "Petty cash expense"));
    let direction = "In";
    let showAllMovements = false;

    const signedMoney = (value) => {
      const n = Number(value) || 0;
      return n > 0 ? "+" + money(n) : n < 0 ? "−" + money(Math.abs(n)) : money(0);
    };
    const badge = (dir) => '<span class="rs-cash-badge ' + (dir === "In" ? "rs-cash-in" : "rs-cash-out") + '">' + (dir === "In" ? "Cash in" : dir === "Out" ? "Cash out" : esc(dir)) + '</span>';

    function receiptLink(url) {
      const value = String(url || "");
      if (!value.startsWith("/private/files/") && !value.startsWith("/files/")) return "";
      return ' <a class="rs-cash-receipt-link" href="' + esc(value) + '" target="_blank" rel="noopener">View receipt</a>';
    }

    function drawDetails() {
      const warning = find("#cash-mapping-warning");
      const missingReasons = (ctx.reasons || []).filter((item) => !item.default_contra_account);
      warning.hidden = !(ctx.can_choose_contra_account && missingReasons.length);
      warning.innerHTML = "";
      if (!warning.hidden) {
        warning.innerHTML = '<strong>Cash accounts need attention</strong><p>No default account is set for ' +
          esc(ctx.company || "this company") + ': ' +
          esc(missingReasons.map((item) => item.reason_name || item.name).join(", ")) +
          '. Choose an account for each movement using these reasons, or set the default accounts on <a href="/desk/till-cash-reason">Till Cash Reason</a>.</p>';
      }
      const s = ctx.summary || {};
      const line = (label, value, cls) => '<div class="rs-cash-summary-row ' + (cls || "") + '"><dt>' + label + '</dt><dd>' + esc(value) + '</dd></div>';
      const blind = !!ctx.blind_cash_count;
      find("#cash-summary").innerHTML = blind ? '<div class="rs-cash-summary-head"><h2>Cash drawer</h2><a href="/register?view=open">Close register</a></div><dl>' +
        line("Opening float", money(s.opening_float)) + '</dl>' : '<div class="rs-cash-summary-head"><h2>Cash drawer</h2><a href="/register?view=open">Close register</a></div><dl>' +
        line("Opening float", money(s.opening_float)) +
        line("Cash sales", money(s.cash_sales)) +
        (Number(s.deposits) ? line("Layaway and on-account cash", signedMoney(s.deposits)) : "") +
        line("Cash in", signedMoney(s.pay_ins)) +
        line("Cash out", signedMoney(-Number(s.pay_outs || 0))) +
        (Number(s.other) ? line("Other adjustments", signedMoney(s.other)) : "") +
        line("Expected cash in drawer", money(s.expected_cash), "rs-cash-expected") +
        '</dl><p class="rs-cash-help">Cash sales are net of change and refunds.</p>';

      const movements = ctx.movements || [];
      // The web cash endpoint returns the most recent movement first.
      find("#cash-movements").innerHTML = '<div class="rs-cash-movements-head"><h2>Cash movements this shift</h2>' +
        (movements.length > 5 ? '<button type="button" class="rs-link" id="cash-show-all" aria-expanded="' + showAllMovements + '">' +
          (showAllMovements ? "Show last 5" : "Show all (" + movements.length + ")") + '</button>' : "") + '</div><div class="rs-cash-table-wrap"><table class="rs-table rs-cash-table">' +
        '<thead><tr><th>Time</th><th>Cash in/Cash out</th><th>Reason</th><th>Note</th><th class="rs-cash-number">Amount</th><th>Cashier</th></tr></thead><tbody>' +
        ((showAllMovements ? movements : movements.slice(0, 5)).map((m) => '<tr><td class="rs-cash-time" data-label="Time">' + esc(formatInvoiceTime(m)) + '</td><td data-label="Type">' + badge(m.direction) +
          '</td><td data-label="Reason">' + esc(m.reason) + '</td><td data-label="Note">' + (m.note ? esc(m.note) : (m.receipt_attachment ? "" : "—")) +
          receiptLink(m.receipt_attachment) +
          '</td><td class="rs-cash-number" data-label="Amount">' + esc(signedMoney(m.direction === "In" ? Math.abs(Number(m.amount)) : -Math.abs(Number(m.amount)))) +
          '</td><td data-label="Cashier">' + esc(m.cashier_name || m.posted_by) + '</td></tr>').join("") ||
          '<tr><td colspan="6" class="rs-cash-empty">No cash movements recorded during this shift.</td></tr>') +
        '</tbody>' + (blind ? "" : '<tfoot><tr><th colspan="4">Net total</th><th class="rs-cash-number" id="cash-net">' + esc(signedMoney(ctx.net_movement)) + '</th><th></th></tr></tfoot>') + '</table></div>';
      const showAll = find("#cash-show-all");
      if (showAll) showAll.onclick = () => { showAllMovements = !showAllMovements; drawDetails(); };
      box.querySelectorAll(".rs-cash-summary-head a").forEach((link) => bindCashCloseLink(link));
    }

    function setError(field, message) {
      const error = find("#" + field.id + "-error");
      error.textContent = message || "";
      error.hidden = !message;
      if (message) field.setAttribute("aria-invalid", "true");
      else field.removeAttribute("aria-invalid");
    }
    const allowedReasons = () => (ctx.reasons || []).filter((r) => !r.direction || r.direction === direction);
    function updateNote() {
      const selected = allowedReasons().find((r) => r.name === reason.value);
      const required = !!(selected && Number(selected.requires_note));
      const receiptAllowed = needsReceipt(selected);
      find("#cash-note-label").textContent = required ? "Note (required)" : receiptAllowed ? "Note (or attach receipt)" : "Note (optional)";
      note.required = required;
      find("#cash-receipt-field").hidden = !receiptAllowed;
      if (!receiptAllowed) {
        receipt.value = "";
      }
      if (!required) setError(note, "");
      setError(receipt, "");
      const missing = !!(selected && !selected.default_contra_account);
      find("#cash-account-field").hidden = !missing;
      find("#cash-account-picker").hidden = !(missing && ctx.can_choose_contra_account);
      if (!missing) {
        contra.value = "";
      }
      setError(contra, "");
      if (missing) {
        const other = selected.name === "Other (In)" || selected.name === "Other (Out)";
        find("#cash-account-message").textContent =
          "No account is set up for '" + selected.name + "'. " +
          (other
            ? (ctx.can_choose_contra_account
              ? "Choose an account below for this movement, or set a default under Retail Store Settings → Default till cash contra account. "
              : "Ask a Store Manager to set Retail Store Settings → Default till cash contra account, or set the default account on Till Cash Reason '" + selected.name + "'. ")
            : (ctx.can_choose_contra_account
              ? "Choose an account below for this movement, or set the default account on Till Cash Reason. "
              : "Ask a Store Manager to record this movement or set the default account on Till Cash Reason '" + selected.name + "'. "));
        if (ctx.can_choose_contra_account) {
          const link = document.createElement("a");
          link.href = other ? "/desk/retail-store-settings" : "/desk/till-cash-reason/" + encodeURIComponent(selected.name);
          link.textContent = other ? "Open Retail Store Settings" : "Open Till Cash Reason";
          find("#cash-account-message").appendChild(link);
          contra.innerHTML = '<option value="">Choose an account</option>' +
            (ctx.contra_accounts || []).map((name) => '<option value="' + esc(name) + '">' + esc(name) + '</option>').join("");
        }
      }
    }
    function showDirection() {
      box.querySelectorAll("[data-cash-direction]").forEach((button) => {
        const active = button.dataset.cashDirection === direction;
        button.setAttribute("aria-pressed", active ? "true" : "false");
        button.classList.toggle("active", active);
      });
      const choices = allowedReasons();
      const selected = choices.some((r) => r.name === reason.value) ? reason.value : "";
      reason.innerHTML = '<option value="">' + (choices.length ? "Choose a reason" : "No reasons available") + '</option>' +
        choices.map((r) => '<option value="' + esc(r.name) + '">' + esc(r.reason_name || r.name) + '</option>').join("");
      reason.value = selected;
      updateNote();
    }
    function setBusy(busy) {
      save.disabled = busy;
      save.textContent = busy ? "Recording…" : "Record";
      box.querySelectorAll("[data-cash-direction]").forEach((button) => { button.disabled = busy; });
      reason.disabled = busy;
      amount.readOnly = busy;
      note.readOnly = busy;
      receipt.disabled = busy;
      contra.disabled = busy;
    }

    box.querySelectorAll("[data-cash-direction]").forEach((button) => {
      button.onclick = () => {
        if (cashSaving) return;
        direction = button.dataset.cashDirection;
        setError(reason, "");
        submitError.hidden = true;
        showDirection();
      };
    });
    amount.oninput = () => setError(amount, "");
    reason.onchange = () => { setError(reason, ""); submitError.hidden = true; updateNote(); };
    note.oninput = () => setError(note, "");
    receipt.onchange = () => { setError(receipt, ""); setError(note, ""); };
    contra.onchange = () => setError(contra, "");

    form.onsubmit = async (event) => {
      event.preventDefault();
      if (cashSaving) return;
      const raw = String(amount.value || "").trim();
      const value = Number(raw);
      let amountError = "";
      if (!raw || !Number.isFinite(value) || value <= 0 || Math.round(value * 100) <= 0) {
        amountError = "Enter a " + directionName() + " amount greater than 0.";
      } else if (!/^\d*(?:\.\d{1,2})?$/.test(raw)) {
        amountError = "Enter a " + directionName() + " amount with no more than 2 decimal places.";
      }
      const selected = allowedReasons().find((r) => r.name === reason.value);
      const enteredNote = note.value.trim();
      setError(amount, amountError);
      setError(reason, selected ? "" : "Choose a reason for this " + directionName() + ".");
      const file = selected && needsReceipt(selected) && receipt.files ? receipt.files[0] : null;
      let noteError = selected && Number(selected.requires_note) && !enteredNote ? "Enter a note for this " + directionName() + "." : "";
      if (selected && needsReceipt(selected) && !enteredNote && !file) {
        noteError = "Add a note or attach a receipt for " + selected.name + ".";
      }
      setError(note, noteError);
      let fileError = "";
      if (file) {
        if (!/\.(pdf|png|jpe?g|webp)$/i.test(file.name)) fileError = "Attach a receipt as a PDF, PNG, JPG, or WebP file.";
        else if (file.size > 5 * 1024 * 1024) fileError = "The receipt attachment must be 5 MB or smaller.";
        else if (!file.size) fileError = "The receipt attachment is empty.";
      }
      setError(receipt, fileError);
      setError(contra, "");
      submitError.hidden = true;
      let accountBlocked = false;
      if (selected && !selected.default_contra_account) {
        if (ctx.can_choose_contra_account) {
          setError(contra, contra.value ? "" : "Choose a contra account for this " + directionName() + ".");
        } else {
          accountBlocked = true;
          submitError.textContent = find("#cash-account-message").textContent + " Nothing was recorded.";
          submitError.hidden = false;
        }
      }
      const invalid = [amount, reason, note, receipt, contra].find((field) => field.getAttribute("aria-invalid") === "true");
      if (invalid) { invalid.focus(); return; }
      if (accountBlocked) return;

      let recorded;
      cashSaving = true;
      setBusy(true);
      try {
        const args = {
          pos_opening_entry: opening, direction: direction, amount: value,
          reason: selected.name, note: enteredNote,
        };
        if (!selected.default_contra_account && ctx.can_choose_contra_account && contra.value) {
          args.contra_account = contra.value;
        }
        if (file) {
          args.receipt_filename = file.name;
          args.receipt_content = await new Promise((resolve, reject) => {
            const reader = new FileReader();
            reader.onload = () => resolve(String(reader.result || "").split(",")[1] || "");
            reader.onerror = () => reject(new Error("The receipt attachment could not be read."));
            reader.readAsDataURL(file);
          });
        }
        recorded = await call("retail_store.pos.till_cash.record_till_cash_movement", args);
      } catch (e) {
        submitError.textContent = e && e.message ? e.message : directionName() + " could not be recorded.";
        submitError.hidden = false;
        setBusy(false);
        cashSaving = false;
        return;
      }
      cashSaving = false;
      setBusy(false);

      const recordedDirection = direction;
      direction = "In";
      amount.value = "";
      reason.value = "";
      note.value = "";
      receipt.value = "";
      contra.value = "";
      submitError.hidden = true;
      [amount, reason, note, receipt, contra].forEach((field) => setError(field, ""));
      showDirection();
      showCashToast((recordedDirection === "In" ? "Cash in" : "Cash out") + " of " + money(value) + " recorded.");
      if (window.rsClearRegisterError) window.rsClearRegisterError();

      const old = find("#cash-refresh-error");
      if (old) old.remove();
      const sequence = ++cashRefreshSequence;
      try {
        const fresh = await call("retail_store.pos.till_cash.get_web_cash_management", { pos_opening_entry: opening });
        if (sequence !== cashRefreshSequence) return;
        ctx = fresh;
        drawDetails();
      } catch (e) {
        // The movement is already saved. Add it locally and ask the cashier to refresh the totals.
        if (recorded) {
          ctx.movements = [Object.assign({}, recorded, { cashier_name: ctx.cashier_name })].concat(ctx.movements || []);
          ctx.net_movement = Math.round((Number(ctx.net_movement || 0) + (recordedDirection === "In" ? value : -value)) * 100) / 100;
          drawDetails();
        }
        const warning = document.createElement("p");
        warning.id = "cash-refresh-error";
        warning.className = "rs-error";
        warning.textContent = "The movement was recorded, but the drawer summary could not be refreshed. Refresh the page to see current totals.";
        find("#cash-summary").appendChild(warning);
      }
    };

    showDirection();
    drawDetails();
    setBusy(cashSaving);
    formatMoneyInputs();
    mountCashManagement(box, dismissEmbedded);
  }

  // Open cash management over the current register screen, preserving the cart.
  function openCashManagementFromRegister() {
    if (state.cardWait || state.cardStarting || state.page === "pay") {
      showRegisterError("Finish the card payment or return to the cart first.");
      return;
    }
    const existing = root.querySelector("#cash-box");
    if (existing) {
      const reopen = existing.querySelector(".rs-cash-reopen");
      if (reopen && !reopen.hidden) reopen.click();
      return;
    }
    if (cashSaving) return;
    const previousFocus = document.activeElement;
    const host = document.createElement("div");
    host.id = "cash-box";
    host.className = "rs-cash-embedded";
    host.innerHTML = '<p>Loading…</p>';
    root.appendChild(host);
    loadCash(() => {
      if (cashSaving) {
        rsAlert("Wait for the cash movement to finish recording.");
        const hostNow = host;
        const overlay = hostNow.querySelector(".rs-cash-overlay");
        const ui = cashPopups.get(hostNow);
        if (overlay && ui) {
          ui.dismissed = false;
          overlay.hidden = false;
          hostNow.querySelector(".rs-cash-reopen").hidden = true;
        }
        return;
      }
      host.remove();
      if (previousFocus && previousFocus.isConnected) previousFocus.focus({ preventScroll: true });
    });
  }

  function mountCashManagement(box, dismissEmbedded) {
    const fields = box.querySelector(".rs-cash-fields");
    if (fields) {
      const noteField = box.querySelector("#cash-note").closest(".rs-cash-field");
      const actions = box.querySelector(".rs-cash-actions");
      const row = document.createElement("div");
      row.className = "rs-cash-note-row";
      fields.after(row);
      row.appendChild(noteField);
      row.appendChild(actions);
    }
    const content = Array.from(box.childNodes);
    box.innerHTML = cashPopupWrap("", '<button type="button" class="rs-btn" data-cash-dismiss>Close</button>', "manage", "");
    const dialog = box.querySelector(".rs-cash-popup");
    const body = dialog.querySelector(".rs-cash-popup-body");
    if (content[0] && content[0].nodeType === 1 && content[0].querySelector(".rs-cash-header")) {
      const header = content.shift();
      const details = header.querySelector(".rs-cash-header");
      dialog.querySelector(".rs-cash-popup-head").appendChild(details);
      if (header.textContent.trim()) content.unshift(header);
    }
    content.forEach((node) => body.appendChild(node));
    box.querySelectorAll(".rs-cash-summary-head a").forEach((link) => bindCashCloseLink(link));
    bindCashPopup(box, "manage", state.boot.shift && state.boot.shift.name, dismissEmbedded);
  }

  function bindCashCloseLink(link) {
    link.onclick = (e) => {
      if (e.ctrlKey || e.metaKey || e.shiftKey || e.altKey) return;
      e.preventDefault();
      if (cashSaving) { rsAlert("Wait for the cash movement to finish recording."); return; }
      state.page = "open";
      state.modal = null;
      render();
      loadOpenClose();
    };
  }

  function val(sel) { const el = root.querySelector(sel); return el ? el.value : ""; }

  function formatMoneyInputs() {
    root.querySelectorAll("#pay-amount, #cash-given, #cash-total-only, #cash-amt, #disc-val").forEach((el) => {
      if (el.value !== "" && !Number.isNaN(Number(el.value))) el.value = Number(el.value).toFixed(2);
      el.addEventListener("blur", () => {
        if (el.value !== "" && !Number.isNaN(Number(el.value))) el.value = Number(el.value).toFixed(2);
      });
    });
  }

  document.addEventListener("click", (e) => {
    if (!state.boot || e.defaultPrevented || e.button !== 0 || e.ctrlKey || e.metaKey || e.shiftKey || e.altKey) return;
    const link = e.target.closest && e.target.closest(".rs-menu a");
    if (!link) return;
    const href = link.getAttribute("href");
    let page = null;
    if (href === "/register?view=cash" || href === "/cash-management") page = "cash";
    else if (href === "/register?view=open") page = "open";
    if (!page) return;
    e.preventDefault();
    if (state.cardWait || state.cardStarting || cashSaving) {
      showRegisterError("Finish the current payment or cash movement first.");
      return;
    }
    if (page === "cash" && state.page === "sell") {
      openCashManagementFromRegister();
      return;
    }
    if (page === "cash" && state.page === "pay") {
      showRegisterError("Finish the payment or return to the cart first.");
      return;
    }
    state.page = page;
    state.modal = null;
    render();
    if (page === "cash") loadCash(); else loadOpenClose();
  });

  setInterval(takeJoinedCustomer, 2000);
  boot().catch((e) => { root.innerHTML = "<p style='padding:24px'>" + esc(e.message) + "</p>"; });
})();
