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
      discount_log: [], expanded: null, exchange: null,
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
        const rules = await call("retail_store.pos.register_discounts.list_selectable_discounts", { pos_profile: state.boot.pos_profile, customer: customer || state.boot.customer });
        const code = (state.cart.coupon_code || "").toUpperCase();
        const rule = state.cart.pricing_rule;
        const ok = (rules || []).some((r) => (rule && r.name === rule) || (code && String(r.coupon_code || "").toUpperCase() === code));
        if (!ok) {
          state.cart.coupon_code = "";
          state.cart.pricing_rule = null;
          state.cart.pricing_rule_title = null;
          state.cart.additional_discount_percentage = 0;
          state.cart.discount_amount = 0;
          rsAlert("The discount was removed because it is not available for this customer.");
        }
      } catch (e) { rsAlert(e.message); }
    }
    await price();
    render();
  }

  async function price() {
    if (cartEmpty()) { state.priced = { items: [], grand_total: 0, net_total: 0, taxes: [], item_count: 0 }; render(); return; }
    const cart = state.cart;
    const priced = await call("retail_store.pos.register.price_cart", { cart: cartPayload() });
    if (state.cart !== cart) return;
    state.priced = priced;
    // A successful re-price means the cart is valid, so drop any stale refusal.
    if (typeof window !== "undefined" && window.rsClearRegisterError) window.rsClearRegisterError();
    render();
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
    const fresh = await callQuietOpening("retail_store.pos.register.get_boot", {});
    state.boot = fresh;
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
    if (!state.boot || !state.boot.opening_status) return Promise.resolve(null);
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
        ".rs-main button, .rs-main input, .rs-main select, .rs-main textarea, " +
        ".rs-pay-screen button, .rs-pay-screen input, .rs-pay-screen select, .rs-pay-screen textarea"
      );
      controls.forEach((el) => {
        if (["discard", "discard-header", "back-cart", "go-open"].includes(el.id)) return;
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
        if (!target || !target.closest || !target.closest(".rs-main, .rs-pay-screen")) return;
        if (target.closest("#discard, #discard-header, #back-cart, #go-open")) return;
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
    const nextBoot = await call("retail_store.pos.register.get_boot");
    const wasOpeningLocked = openingLocked();
    state.boot = nextBoot;
    acceptBootOpening(wasOpeningLocked);
    if (state.boot.taxes_and_charges) state.cart.taxes_and_charges = state.boot.taxes_and_charges;
    await refreshParked();
    await restoreCardDraft();
    const view = new URLSearchParams(location.search).get("view");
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
    if (btn) btn.textContent = "Complete sale (" + completeLeft + ")";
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
        items.map((i) => '<div class="rs-total-row"><span>' + esc(i.qty) + ' &nbsp; ' + esc(i.item_name) + lineDiscountTag(i) + '</span><span>' + lineAmount(i) + '</span></div>').join("") +
        (discount ? '<div class="rs-total-row"><span>' + esc(c.title || "Discount") + '</span><span>−' + money(discount) + '</span></div>' : '') +
        savingsLine({ items: items, discount_amount: discount }) +
        '<div class="rs-total-row"><span>Subtotal</span><span>' + money(subtotal) + '</span></div>' +
        ((p.taxes || inv.taxes || []).map((t) => '<div class="rs-total-row"><span>' + esc(taxLabel(t)) + '</span><span>' + money(t.tax_amount) + '</span></div>').join("")) +
        '<div class="rs-total-row"><strong>SALE TOTAL</strong><strong>' + money(inv.grand_total || p.grand_total) + '</strong></div>' +
        payments.map((pay) => '<div class="rs-total-row"><span>' + esc(pay.mode_of_payment) + '</span><span>' + money(pay.amount) + '</span></div>').join("") +
        (rounding ? '<div class="rs-total-row"><span>Cash rounding</span><span>' + (rounding > 0 ? "+" : "−") + money(Math.abs(rounding)) + '</span></div>' : '') +
        (c.exchange ? '<div class="rs-total-row"><span>Returned items (' + esc(c.exchange.return_invoice) + ')</span><span>−' + money(c.exchange.credit) + '</span></div>' : '') +
        (c.exchange && c.exchange.refund ? '<div class="rs-total-row"><span>Refunded, ' + esc(c.exchange.refund.mode_of_payment) + '</span><span>' + money(c.exchange.refund.amount) + '</span></div>' : '') +
        '<div class="rs-total-row"><span>TO PAY</span><span>' + money(0) + '</span></div>' +
        (Number(c.change || inv.change || 0) ? '<div class="rs-total-row"><span>Change due</span><span>' + money(c.change || inv.change) + '</span></div>' : '') +
      '</section>' +
      '<section class="rs-pay-right rs-done-card">' +
        '<div class="rs-done-check" aria-hidden="true">✓</div>' +
        '<h1>' + (c.exchange ? (c.exchange.return_invoice === inv.name ? "Return completed" : "Exchange completed") : "Sale completed") + '</h1>' +
        (c.exchange && c.exchange.refund ? '<p class="rs-done-change">Give back ' + money(c.exchange.refund.amount) + ' · ' + esc(c.exchange.refund.mode_of_payment) + '</p>' : '') +
        (inv.posting_date ? '<p>' + esc(formatInvoiceTime(inv)) + '</p>' : '') +
        (Number(c.change || 0) ? '<p class="rs-done-change">Change due ' + money(c.change) + '</p>' : '') +
        '<p><button class="rs-link" id="print-receipt">Print receipt</button> · <button class="rs-link" id="gift-receipt">Gift receipt</button></p>' +
        '<label for="receipt-email">Add a customer to email them a receipt</label>' +
        '<div class="customer" style="position:relative"><input id="receipt-email" placeholder="Customer email" value="' + esc(c.email || "") + '"><div id="cust-results"></div></div>' +
        '<p><button class="rs-btn" id="email-receipt">Email receipt</button></p>' +
        '<button class="rs-btn primary rs-complete" id="complete-sale">Complete sale (30)</button>' +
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
    if (!state.boot) { root.innerHTML = "<p style='padding:24px'>Loading register…</p>"; return; }
    if (state.page === "pay") { root.innerHTML = payScreen(); bind(); formatMoneyInputs(); paintCardModal(); paintOpeningLock(); return; }
    if (state.page === "done") {
      root.innerHTML = '<div class="rs-register-head">' + (state.boot.pos_profile ? '<p class="rs-profile-sub">' + esc(state.boot.pos_profile) + '</p>' : '') + '<span class="rs-status-badge ' + (state.boot.shift ? 'open' : 'closed') + '">' + (state.boot.shift ? 'Open' : 'Closed') + '</span></div>' + completionScreen();
      bindCompletion();
      paintCardModal(); paintOpeningLock();
      return;
    }
    const profile = state.boot.pos_profile ? ('<p class="rs-profile-sub">' + esc(state.boot.pos_profile) + '</p>') : '';
    const badge = '<span class="rs-status-badge ' + (state.boot.shift ? 'open' : 'closed') + '">' + (state.boot.shift ? 'Open' : 'Closed') + '</span>';
    root.innerHTML = '<div class="rs-register-head">' + profile + badge + '</div>' + `
      ${state.page === "sell" ? sellView() : `<section class="rs-page">${pageView()}</section>`}
      ${state.modal ? modalView() : ""}`;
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
    return '<span class="rs-line-discount">' + esc(tag) + "</span>";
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
  function discountLine(p) {
    const amount = saleDiscount(p);
    if (!amount) return "";
    const title = state.cart.pricing_rule_title || (state.cart.coupon_code ? state.cart.coupon_code + " discount" : "Discount");
    return '<div class="rs-total-row"><span>' + esc(title) + '</span><span>−' + money(amount) + '</span></div>';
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

  function sellView() {
    const p = state.priced || {};
    const parkedCount = state.parked.length;
    const closed = !registerIsOpen() || openingLocked();
    return `
      <div class="rs-main">
        <section class="rs-sell">
          <div class="rs-top">
            <strong>Search for products</strong>
            <div class="actions">
              ${parkedCount ? '<button class="rs-link" id="retrieve">Retrieve sale</button>' : ""}
              <button class="rs-link" id="park" ${cartEmpty() ? "disabled" : ""}>Park sale</button>
              <button class="rs-link" id="discard-header" ${cartEmpty() ? "disabled" : ""}>Discard sale</button>
            </div>
          </div>
          ${closed && !openingLocked() ? `<div class="rs-banner">Open the register before selling. <button class="rs-btn primary" id="go-open">Open register</button></div>` : ""}
          <div class="rs-search">
            <input id="search" placeholder="Start typing or scanning" autocomplete="off" ${closed ? "disabled" : ""}>
            <span class="kbd" title="Shortcut S"><svg class="rs-ico" viewBox="0 0 24 24" aria-hidden="true"><circle cx="11" cy="11" r="7" fill="none" stroke="currentColor" stroke-width="2"/><path d="M20 20l-3.5-3.5" fill="none" stroke="currentColor" stroke-width="2"/></svg></span>
          </div>
          <div id="results" class="rs-results" hidden></div>
          ${state.returnSource ? `<div class="rs-banner rs-return-source"><strong>Return or exchange for ${esc(state.returnSource.name)}</strong>
            <p>Choose what comes back. Add new items to the sale to exchange them.</p>
            <div>${(state.returnSource.items || []).map((i) => `<button class="rs-btn" data-return-item="${esc(i.row)}" ${i.returnable_qty > returnedQty(i.row) ? "" : "disabled"}>Return ${esc(i.item_name)} (${esc(roundMoney(i.returnable_qty - returnedQty(i.row)))} left)</button>`).join(" ")}</div></div>` : ""}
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
            ${returnLines().map((i) => `<div class="rs-line rs-return-line">
              <span></span><span>−${esc(i.qty)}</span><span>${esc(i.item_name)} <small>Return</small></span><span>${returnAmount(i)}</span>
              <button class="rs-link" data-return-del="${esc(i.row)}" aria-label="Don't return">🗑</button>
            </div>`).join("")}
            ${state.cart.items.map((i, idx) => `<div class="rs-line">
              <button class="rs-link" data-expand-line="${idx}">${state.cart.expanded === idx ? "▾" : "▸"}</button>
              <span>${i.qty}</span><span>${esc(i.item_name || i.item_code)}${lineDiscountTag(displayedCartLine(i, idx))}</span><span>${lineAmount(displayedCartLine(i, idx))}</span>
              <button class="rs-link" data-del="${idx}">🗑</button>
              ${state.cart.expanded === idx ? `<div class="rs-line-detail">
                <div class="rs-tabs"><button class="active">Details</button></div>
                <div class="qty">Quantity
                  <button class="rs-btn" data-qty="${idx}" data-step="-1">−</button>
                  <input data-qty-input="${idx}" type="number" min="1" value="${i.qty}" style="width:56px">
                  <button class="rs-btn" data-qty="${idx}" data-step="1">+</button>
                </div>
                ${lineDetail(i, idx)}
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
            <div class="rs-notice-slot" data-register-notice></div>
            ${discountLine(p)}
            ${savingsLine(p)}
            <div class="rs-total-row"><span>Subtotal</span><span>${money(p.discount_amount ? preDiscountSubtotal(p) : (p.net_total || 0))}</span></div>
            ${(p.taxes || []).map((t) => `<div class="rs-total-row"><button class="link" id="tax-pick">${esc(taxLabel(t))}</button><span>${money(t.tax_amount)}</span></div>`).join("") || `<div class="rs-total-row"><button class="link" id="tax-pick">Tax</button><span>${money(0)}</span></div>`}
            ${cashRoundingLine(p)}
            ${exchangeLines(p)}
            <button class="rs-pay" id="pay" ${cartEmpty() || !registerIsOpen() || openingLocked() || hasZeroPrice() ? "disabled" : ""}><span>${esc(payButton(p).label)}</span><span>${money(payButton(p).amount || 0)}</span></button>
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
        <button class="rs-link" id="back-cart">← Sale</button>
        ${(p.items || []).map((i) => `<div class="rs-total-row"><span>${i.qty} &nbsp; ${esc(i.item_name)}${lineDiscountTag(i)}</span><span>${lineAmount(i)}</span></div>`).join("")}
        <div class="rs-notice-slot" data-register-notice></div>
        ${discountLine(p)}
        ${savingsLine(p)}
        <div class="rs-total-row"><span>Subtotal</span><span>${money(p.discount_amount ? preDiscountSubtotal(p) : p.net_total)}</span></div>
        ${p.discount_amount ? `<div class="rs-total-row"><span>Net</span><span>${money(p.net_total)}</span></div>` : ""}
        ${cashRoundingLine(p)}
        ${(p.taxes || []).map((t) => `<div class="rs-total-row"><span>${esc(taxLabel(t))}</span><span>${money(t.tax_amount)}</span></div>`).join("")}
        <div class="rs-total-row"><strong>SALE TOTAL ${p.item_count || itemCount()} item</strong><strong>${money(p.grand_total)}</strong></div>
        ${(state.cart.payments || []).map((pay) => `<div class="rs-total-row"><span>${esc(pay.mode_of_payment)}</span><span>${money(pay.amount)}</span></div>`).join("")}
        ${returnLines().map((i) => `<div class="rs-total-row"><span>−${esc(i.qty)} &nbsp; ${esc(i.item_name)} (return)</span><span>${returnAmount(i)}</span></div>`).join("")}
        ${exchangeLines(p)}
        <div class="rs-total-row"><span>Balance</span><span>${money(p.remaining || 0)}</span></div>
      </section>
      <section class="rs-pay-right">
        <div class="customer" style="position:relative">
            <input id="customer" placeholder="Add a customer" value="${esc(state.cart.customer_name || "")}">
            <span class="kbd" title="Shortcut C" style="position:absolute;right:8px;top:8px"><svg class="rs-ico" viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="8" r="4" fill="none" stroke="currentColor" stroke-width="2"/><path d="M4 20c1.5-4 14.5-4 16 0" fill="none" stroke="currentColor" stroke-width="2"/></svg></span>
            <div id="cust-results"></div>
          </div>
        <div class="rs-top"><h1>Pay</h1></div>
        <div id="pay-notice" class="rs-pay-notice" hidden></div>
        ${refund ? `<p>Refund ${money(refund)} with:</p>
        <div class="rs-modes">${(ex.refund_modes || []).map((m) => `<button data-refund-mode="${esc(m.mode_of_payment)}" ${m.max != null && refund > Number(m.max) + 0.009 ? "disabled" : ""}>${esc(m.mode_of_payment).toUpperCase()}</button>`).join("") || "<p>This register has no way to refund it. Ask a manager to do the return in the Desk.</p>"}</div>
        <p>To refund a card, ask a manager to do the return in the Desk.</p>` : nothingDue ? `<p>The returned items pay for the new ones.</p>
        <button class="rs-btn primary" id="finish-exchange">Finish exchange</button>` : `
        <input id="pay-amount" type="number" step="0.01" value="${esc(Number(state.payAmount || p.remaining || p.grand_total || 0).toFixed(2))}" style="text-align:right;font-size:22px;font-weight:700">
${state.cart.name && (state.cart.payments || []).length && Number(p.remaining) <= 0 ? '<button class="rs-btn primary" id="finish-saved-sale">Finish saved sale</button>' : ''}
        <p>Edit to make a partial payment</p>
        <div class="rs-modes" style="margin-top:16px">
          ${modes.map((m) => `<button ${m.accepted ? "" : "disabled title='Not available on the web register yet'"} data-mode="${esc(m.mode_of_payment)}" data-cash="${m.is_cash ? 1 : 0}" data-card="${m.is_card ? 1 : 0}" data-gift="${m.is_gift_card || m.is_expired_gift_card ? 1 : 0}">${m.n} - ${esc(m.mode_of_payment).toUpperCase()}</button>`).join("")}
        </div>
        ${hasCustomer ? "" : '<p style="margin-top:16px">Add a customer to pay with the following options:</p>'}
        <div class="rs-modes">
          <button data-special="loyalty" ${hasCustomer ? "" : "disabled"}>Loyalty</button>
          <button data-special="layaway" ${hasCustomer ? "" : "disabled"}>Layaway</button>
          <button data-special="credit" ${hasCustomer ? "" : "disabled"}>Store credit</button>
          <button data-special="account" ${hasCustomer && !ex ? "" : "disabled"}>On account</button>
        </div>`}
      </section>
    </div>${state.modal ? modalView() : ""}`;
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
        <div><label>City</label><input id="c-city" placeholder="Enter a city" value="${esc((state.boot.customer_address_defaults || {}).city || "")}"></div>
        <div><label>Province</label><input id="c-state" placeholder="Select a province" value="${esc((state.boot.customer_address_defaults || {}).province || "")}"></div>
        <div><label>Postcode</label><input id="c-pin" placeholder="Enter a postcode"></div>
        <div><label>Country</label><input id="c-country" value="${esc((state.boot.customer_address_defaults || {}).country || "")}"></div>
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
        if (!(await ensureOpeningCurrent())) return;
        const rows = await call("retail_store.pos.register.search_items", { query: q, pos_profile: state.boot.pos_profile });
        if (openingLocked()) { paintOpeningLock(); return; }
        if (rows.length === 1 && (q === rows[0].item_code || q.length >= 8)) { addItem(rows[0]); search.value = ""; box.hidden = true; return; }
        box.hidden = false;
        box.innerHTML = rows.map((r) => `<button data-add="${esc(r.item_code)}"><span>${esc(r.item_name)}<small style="display:block;color:var(--rs-muted)">${esc(r.item_code)}</small></span><span>${money(r.rate)}</span></button>`).join("");
        box.querySelectorAll("[data-add]").forEach((btn) => btn.onclick = async () => {
          if (!(await ensureOpeningCurrent())) return;
          addItem(await call("retail_store.pos.register.get_item", { item_code: btn.dataset.add, pos_profile: state.boot.pos_profile }));
          search.value = ""; box.hidden = true;
        });
      }, 200);
      search.onkeydown = (e) => { if (e.key === "Enter") search.oninput(); };
    }
    root.querySelectorAll(".rs-tile").forEach((t) => t.onclick = async () => {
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
      state.modal = { type: "discount", kind: "%", value: state.cart.additional_discount_percentage || "", rules };
      render();
    };
    const promo = root.querySelector("#promo"); if (promo) promo.onclick = () => { state.modal = { type: "promo" }; render(); };
    const noteToggle = root.querySelector("#note-toggle"); if (noteToggle) noteToggle.onclick = () => { state.noteOpen = !state.noteOpen; render(); };
    const note = root.querySelector("#sale-note"); if (note) note.onchange = () => { state.cart.remarks = note.value; price(); };
    root.querySelectorAll("#discard, #discard-header").forEach((b) => b.onclick = discardSale);
    const taxPick = root.querySelector("#tax-pick"); if (taxPick) taxPick.onclick = () => { state.modal = { type: "tax" }; render(); };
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
    root.querySelectorAll("[data-dtype]").forEach((b) => b.onclick = () => { state.modal.kind = b.dataset.dtype; render(); });
    const discAdd = root.querySelector("#disc-add"); if (discAdd) discAdd.onclick = applyDiscount;
    const discClear = root.querySelector("#disc-clear"); if (discClear) discClear.onclick = () => {
      state.cart.additional_discount_percentage = 0; state.cart.discount_amount = 0;
      state.cart.manual_sale_discount_percentage = 0; state.cart.manual_sale_discount_amount = 0;
      state.cart.pricing_rule = null; state.cart.pricing_rule_title = null; state.cart.coupon_code = "";
      state.cart.discount_log = []; state.modal = null; price();
    };
    root.querySelectorAll("[data-rule]").forEach((b) => b.onclick = async () => {
      try {
        const cart = state.cart;
        const priced = await call("retail_store.pos.register_discounts.apply_selectable_discount", { cart: cartPayload(), pricing_rule: b.dataset.rule });
        if (state.cart !== cart) return;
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
        box.querySelectorAll("[data-cust]").forEach((b) => b.onclick = () => { box.innerHTML = ""; applyCustomer(b.dataset.cust, b.dataset.name); });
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
    root.querySelectorAll("[data-return-item]").forEach((b) => b.onclick = async () => {
      if (state.boot.opening_status && !(await ensureOpeningCurrent())) return;
      if (!state.cart.exchange) return;
      const src = (state.returnSource.items || []).find((i) => i.row === b.dataset.returnItem);
      const left = src ? roundMoney(Number(src.returnable_qty) - returnedQty(src.row)) : 0;
      if (left <= 0) return;
      const lines = state.cart.exchange.return_items;
      const line = lines.find((i) => i.row === src.row);
      if (line) line.qty = roundMoney(Number(line.qty) + Math.min(1, left));
      else lines.push({ row: src.row, item_name: src.item_name, rate: src.rate, qty: Math.min(1, left) });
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
      item_code: item.item_code, item_name: item.item_name, qty: 1, rate: item.rate,
      price_list_rate: item.rate || 0, open_price: false
    });
    await price();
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
      item_code: item.item_code, item_name: item.item_name, qty: 1, rate: value,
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
  async function applyDiscount() {
    const value = Number(root.querySelector("#disc-val").value || 0);
    const limit = state.boot.discount_limit;
    const couponName = state.cart.pricing_rule_title || state.cart.coupon_code;
    // Promotions stay on the sale. Only the typed discount is checked against the role limit.
    const promoHoldsAdditional = state.cart.pricing_rule && !state.cart.coupon_code;
    if (state.modal.kind === "%") {
      if (limit != null && value > limit) { root.querySelector("#disc-err").textContent = discountLimitMessage(limit); return; }
      if (promoHoldsAdditional) {
        state.cart.manual_sale_discount_percentage = value;
        state.cart.manual_sale_discount_amount = 0;
      } else {
        state.cart.additional_discount_percentage = value; state.cart.discount_amount = 0;
        state.cart.manual_sale_discount_percentage = 0; state.cart.manual_sale_discount_amount = 0;
      }
    } else if (promoHoldsAdditional) {
      state.cart.manual_sale_discount_amount = value;
      state.cart.manual_sale_discount_percentage = 0;
    } else {
      state.cart.discount_amount = value; state.cart.additional_discount_percentage = 0;
      state.cart.manual_sale_discount_percentage = 0; state.cart.manual_sale_discount_amount = 0;
    }
    state.cart.manual_whole_sale = value > 0 ? 1 : 0;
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
      state.modal = null;
      if (created.existing) await applyCustomer(created.existing, created.existing_name);
      else await applyCustomer(created.customer, created.customer_name);
    } catch (e) { const err = root.querySelector("#cust-err"); if (err) err.textContent = e.message; }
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
    await submitTender(state.modal.mode, amount, code);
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
    return '<div style="margin-top:6px"><input type="text" class="form-control" maxlength="1000" data-card-note="' + esc(t.key) +
      '" aria-label="Manager acknowledgement note" placeholder="Manager note (required)"> ' +
      '<button type="button" class="rs-btn" data-card-ack="' + esc(t.key) + '">Acknowledge</button></div>';
  }

  function helcimReconciliationView(r) {
    if (!r || (!r.available && !Number(r.register_total))) return "";
    let html = "<h3>Helcim reconciliation</h3>";
    const offline = (r.card_check_issues || []).filter((i) => i.kind === "unavailable");
    for (const i of offline) {
      html += '<div class="rs-banner" role="alert"><strong>' + esc(i.warning) + '</strong>' + cardAcknowledgementView(r, i) + '</div>';
    }
    if (!r.available) html += '<div class="rs-banner" role="status">Helcim transaction records are not available. Check the card reader report.</div>';
    html += "<p>Helcim: " + esc(money(r.helcim_total)) + " · Register: " + esc(money(r.register_total)) + " · Matched: " + esc(r.matched_count || 0) + "</p>";
    let warnings = 0;
    let items = "";
    for (const t of r.unmatched_transactions || []) {
      warnings++;
      const label = t.warning || (Number(t.amount) < 0 ? "Helcim refund with no matching register payment" : "Charged on Helcim but no matching submitted sale payment");
      items += "<li>" + (t.warning ? "<strong>" + esc(label) + "</strong>" : esc(label)) + ": " + esc(money(t.amount)) + " · " + esc(t.transaction_id || t.transaction) +
        (t.invoice ? " · " + esc(t.invoice) : "") + (t.time ? " · " + esc(formatRegisterTime(t.time)) : "") +
        (t.key ? " · " + esc(t.status) + cardAcknowledgementView(r, t) : "") + "</li>";
    }
    for (const p of r.unmatched_payments || []) {
      warnings++;
      items += "<li>Register card payment with no matching Helcim transaction: " + esc(money(p.amount)) + " · " + esc(p.invoice) +
        (p.reference_no || p.transaction ? " · " + esc(p.reference_no || p.transaction) : "") + "</li>";
    }
    for (const t of r.unresolved || []) {
      warnings++;
      items += "<li>Helcim status unknown (" + esc(t.status) + "): " + esc(money(t.amount)) + " · " + esc(t.transaction) +
        (t.invoice ? " · " + esc(t.invoice) : "") + ". Check the reader.</li>";
    }
    if (warnings) html += '<div class="rs-banner" role="status"><strong>Card reconciliation warnings: ' + warnings + '</strong><ul>' + items + "</ul></div>";
    else if (r.available && !r.card_check_warning) html += "<p>All Helcim transactions match the register.</p>";
    const manual = r.manual_cancellations || [];
    if (manual.length) {
      html += '<div id="close-manual-cancellations"><h4>Manually cancelled card attempts</h4><ul>';
      for (const t of manual) {
        html += "<li>" + esc(t.transaction) + " · " + esc(money(t.amount)) +
          (t.invoice ? " · " + esc(t.invoice) : "") + " · " + esc(t.note) +
          " · " + esc(t.user) + " · " + esc(formatRegisterTime(t.time)) +
          (t.status && t.status !== "Cancelled" ? " · Current status: " + esc(t.status) : "") + "</li>";
      }
      html += "</ul></div>";
    }
    return html;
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
          if (openingLocked()) {
            const url = new URL(location.href);
            if (url.searchParams.get("view") === "open") {
              url.searchParams.delete("view");
              history.replaceState(null, "", url.pathname + url.search + url.hash);
            }
            await boot();
            if (!state.cardWait) { state.page = "sell"; render(); }
          } else {
            await boot();
          }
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
      <p>Outlet: ${esc(ctx.outlet)}<br>Register: ${esc(ctx.register)}<br>Closure #: ${esc(ctx.closure_number)}<br>Opening time: ${esc(formatRegisterTime(ctx.opening_time))}</p>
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
          ${closePaymentRows(ctx).map((m) => {
            const counted = m.is_cash ? cashCounted(ctx) : (m.system_tracked ? m.expected_amount : (state.close.counted[m.mode_of_payment] ?? ""));
            const diff = m.system_tracked ? "-" : ((Number(counted) || 0) - Number(m.expected_amount)).toFixed(2);
            return `<tr>
              <td>${esc(m.mode_of_payment)}</td>
              <td>${money(m.expected_amount)}</td>
              <td>${m.is_cash || m.system_tracked ? money(counted) : `<input data-count="${esc(m.mode_of_payment)}" value="${esc(counted)}">`}</td>
              <td>${diff}</td>
            </tr>`;
          }).join("")}
          <tr><td>Totals</td><td>${money(ctx.expected_total != null ? ctx.expected_total : totalExpected(ctx))}</td><td>${money(totalCounted(ctx))}</td><td></td></tr>
        </tbody>
      </table>
      ${ctx.exchange_clearing_warning ? `<div class="rs-banner" role="status">${esc(ctx.exchange_clearing_warning)}</div>` : ""}
      <h3>Returns and exchanges</h3>
      <p>Returns: ${esc(ctx.returns_count || 0)} · ${money(ctx.returns_total || 0)}</p>
      <p>Exchanges: ${esc(ctx.exchanges_count || 0)} · ${money(ctx.exchanges_total || 0)}</p>
      ${helcimReconciliationView(ctx.helcim_reconciliation)}
      <h3>Closing summary</h3>
      <h4 style="margin-bottom:8px">Discounts by cashier</h4>
      <table class="rs-table" id="close-discounts">
        <thead><tr><th>Cashier</th><th>Discounted sales</th><th>Manual</th><th>Promotions</th><th>Total discounts</th></tr></thead>
        <tbody>
          ${(ctx.discounts_by_cashier || []).map((d) => `<tr><td>${esc(d.cashier_name || d.cashier)}</td><td>${esc(d.discounted_sales)}</td><td>${money(d.manual_total || 0)}</td><td>${money(d.promo_total || 0)}</td><td>${money(d.discount_total)}</td></tr>`).join("") || '<tr><td colspan="5">No discounts this session.</td></tr>'}
        </tbody>
      </table>
      ${openPriceCloseView(ctx)}
      <label>Note</label>
      <textarea id="close-note" placeholder="Type to add a register closure note">${esc(state.close.note)}</textarea>
      <p><button class="rs-btn primary" id="do-close"${ctx.helcim_reconciliation && ctx.helcim_reconciliation.card_close_blocked ? ' disabled' : ''}>Close register</button></p>`;
    bindDenom(ctx, "close");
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
      closePaymentRows(ctx).forEach((m) => { if (!m.is_cash) other[m.mode_of_payment] = m.system_tracked ? m.expected_amount : (state.close.counted[m.mode_of_payment] || m.expected_amount); });
      try {
        await call("retail_store.pos.cash.close_register", {
          pos_opening_entry: ctx.pos_opening_entry, cash_amounts, other_amounts: other, notes: state.close.note,
        });
      } catch (e) {
        // The final check may have found a new approval or lost contact with Helcim.
        if (ctx.helcim_reconciliation && ctx.helcim_reconciliation.available) await loadOpenClose();
        throw e;
      }
      writeParked([]); state.boot.shift = null; state.page = "open"; await boot();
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
    return '<section id="close-open-prices"><h4 style="margin-bottom:8px">Misc / open-price sales</h4>' +
      (body || '<p>No misc / open-price sales this session.</p>') + '</section>';
  }

  function denomTable(denoms) {
    return `<table class="rs-table"><thead><tr><th>Denomination</th><th>Quantity</th><th>Amount</th></tr></thead><tbody>
      ${(denoms || []).filter((d) => Number(d.value) >= 0.05).map((d) => `<tr><td>${esc(d.label)}</td><td><input data-denom="${esc(d.key)}" type="number" min="0" value="${esc(state.close.counts[d.key] || 0)}"></td><td>${money((state.close.counts[d.key] || 0) * d.value)}</td></tr>`).join("")}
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

  async function loadCash() {
    const box = root.querySelector("#cash-box");
    if (!box) return;
    if (!state.boot.shift) {
      box.innerHTML = '<section class="rs-cash-card"><dl class="rs-cash-header"><div><dt>Register</dt><dd>' + esc(state.boot.pos_profile || "—") +
        '</dd></div><div><dt>Open shift</dt><dd>No open shift</dd></div><div><dt>Cashier</dt><dd>' + esc(state.boot.full_name || state.boot.user || "—") +
        '</dd></div></dl><p>Open the register before managing cash. <a href="/register?view=open">Open register</a></p></section>';
      return;
    }
    const opening = state.boot.shift.name;
    let ctx;
    try {
      ctx = await call("retail_store.pos.till_cash.get_web_cash_management", { pos_opening_entry: opening });
    } catch (e) {
      box.innerHTML = '<section class="rs-cash-card"><p class="rs-error">' + esc(e.message || "Cash management could not be loaded.") + '</p><button type="button" class="rs-link" id="cash-retry">Try again</button></section>';
      box.querySelector("#cash-retry").onclick = () => loadCash();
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
      '<div class="rs-cash-field"><label for="cash-note" id="cash-note-label">Note (optional)</label>',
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
      find("#cash-summary").innerHTML = '<div class="rs-cash-summary-head"><h2>Cash drawer</h2><a href="/register?view=open">Close register</a></div><dl>' +
        line("Opening float", money(s.opening_float)) +
        line("Cash sales", money(s.cash_sales)) +
        (Number(s.deposits) ? line("Layaway and on-account cash", signedMoney(s.deposits)) : "") +
        line("Cash in", signedMoney(s.pay_ins)) +
        line("Cash out", signedMoney(-Number(s.pay_outs || 0))) +
        (Number(s.other) ? line("Other adjustments", signedMoney(s.other)) : "") +
        line("Expected cash in drawer", money(s.expected_cash), "rs-cash-expected") +
        '</dl><p class="rs-cash-help">Cash sales are net of change and refunds.</p>';

      const movements = ctx.movements || [];
      find("#cash-movements").innerHTML = '<h2>Cash movements this shift</h2><div class="rs-cash-table-wrap"><table class="rs-table rs-cash-table">' +
        '<thead><tr><th>Time</th><th>Cash in/Cash out</th><th>Reason</th><th>Note</th><th class="rs-cash-number">Amount</th><th>Cashier</th></tr></thead><tbody>' +
        (movements.map((m) => '<tr><td class="rs-cash-time" data-label="Time">' + esc(formatInvoiceTime(m)) + '</td><td data-label="Type">' + badge(m.direction) +
          '</td><td data-label="Reason">' + esc(m.reason) + '</td><td data-label="Note">' + (m.note ? esc(m.note) : (m.receipt_attachment ? "" : "—")) +
          receiptLink(m.receipt_attachment) +
          '</td><td class="rs-cash-number" data-label="Amount">' + esc(signedMoney(m.direction === "In" ? Math.abs(Number(m.amount)) : -Math.abs(Number(m.amount)))) +
          '</td><td data-label="Cashier">' + esc(m.cashier_name || m.posted_by) + '</td></tr>').join("") ||
          '<tr><td colspan="6" class="rs-cash-empty">No cash movements recorded during this shift.</td></tr>') +
        '</tbody><tfoot><tr><th colspan="4">Net total</th><th class="rs-cash-number" id="cash-net">' + esc(signedMoney(ctx.net_movement)) + '</th><th></th></tr></tfoot></table></div>';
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
