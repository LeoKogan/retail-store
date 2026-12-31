// Offline frontend tests for compact register popups and printable slips.
const fs = require("fs");
const path = require("path");
const vm = require("vm");
const assert = require("assert");
const src = fs.readFileSync(path.join(__dirname, "../public/js/web_register.js"), "utf8");
const css = fs.readFileSync(path.join(__dirname, "../public/css/web_register.css"), "utf8");
function extract(start, end) {
  const a = src.indexOf(start), b = src.indexOf(end, a + start.length);
  assert(a >= 0 && b > a, start + " / " + end);
  return src.slice(a, b);
}
function el() {
  const classes = new Set(), listeners = {}, children = {};
  return {
    hidden: false, disabled: false, value: "", dataset: {}, innerHTML: "", isConnected: true, matches() { return false; },
    listeners, children, focus() { document.activeElement = this; },
    addEventListener(name, fn) { listeners[name] = fn; },
    classList: {
      toggle(name, on) { if (on) classes.add(name); else classes.delete(name); },
      add(name) { classes.add(name); }, remove(name) { classes.delete(name); },
      contains(name) { return classes.has(name); },
    },
    setAttribute(k, v) { (this.attrs || (this.attrs = {}))[k] = v; },
    querySelector(sel) { return children[sel] || (children[sel] = el()); },
    querySelectorAll() { return []; },
    closest() { return null; }, contains() { return true; },
    getClientRects() { return [1]; },
    remove() { if (document.host === this) document.host = null; },
    appendChild(child) { this.child = child; },
  };
}
const document = {
  body: el(), activeElement: null, host: null,
  createElement() { return el(); },
  getElementById(id) { return id === "rs-register-slip-host" ? this.host : null; },
  querySelectorAll() { return this.links || []; },
};
document.body.appendChild = function(child) { document.host = child; };
const state = {boot: {pos_profile: "Till 1", currency: "CAD", shift: {name: "OPEN-1"},
  opening_status: {status: "ok"}}, close: {counts: {}, cashMode: "denom"}};
const calls = [], alerts = [];
let printed = 0;
const c = {
  document, state, console, root: el(),
  esc: v => String(v == null ? "" : v).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;"),
  money: v => "$" + Number(v || 0).toFixed(2),
  rsAlert: m => alerts.push(m),
  openingLocked: () => false, openingCrossedMidnight: () => false,
  call: async (method, args) => { calls.push({method, args}); return c.slip; },
};
c.window = {print() { assert(document.body.classList.contains("rs-printing-register-slip")); printed++; }};
vm.createContext(c);
vm.runInContext(
  extract("  function updateRegisterMenu", "  function setOpeningStatus") +
  extract("  const cashPopups =", "  function closePaymentRows") +
  extract("  function denomTable", "  function denomTotal") +
  extract("  function slipDetails", "  function showCashToast") +
  "\nObject.assign(this,{updateRegisterMenu,syncRegisterMenu,cashPopupWrap,bindCashPopup,closeItems,closeMore,bindCloseLists,denomTable,bindDenom,slipDetails,showRegisterSlip,addReprintButton});",
  c
);

function popup() {
  const box = el(), overlay = el(), dialog = el(), reopen = el(), cancel = el();
  box.children[".rs-cash-overlay"] = overlay;
  box.children[".rs-cash-popup"] = dialog;
  box.children[".rs-cash-reopen"] = reopen;
  dialog.querySelector = () => null;
  box.querySelectorAll = sel => sel === "[data-cash-dismiss]" ? [cancel] : [];
  return {box, overlay, dialog, reopen, cancel};
}

(async () => {
  const html = c.cashPopupWrap("<p>Body</p>", '<button data-cash-dismiss>Cancel</button>', "open", "");
  assert.match(html, /role="dialog"/);
  assert.match(html, /aria-modal="true"/);
  assert.match(html, /rs-cash-popup-foot/);

  const p = popup();
  c.bindCashPopup(p.box, "open", "Till 1");
  assert.equal(p.overlay.hidden, false);
  p.cancel.onclick();
  assert.equal(p.overlay.hidden, true);
  assert.equal(p.reopen.hidden, false);
  c.bindCashPopup(p.box, "open", "Till 1");
  assert.equal(p.overlay.hidden, true, "redraw keeps dismissal");
  p.reopen.onclick();
  assert.equal(p.overlay.hidden, false);
  p.dialog.listeners.keydown({key: "Escape", preventDefault() {}, stopPropagation() {}});
  assert.equal(p.overlay.hidden, true);

  const denominations = [
    {key: "0.05", label: "$0.05", value: 0.05, kind: "coin"},
    {key: "20", label: "$20", value: 20, kind: "bill"},
  ];
  const table = c.denomTable(denominations);
  assert.match(table, /<h3>Coins<\/h3>/);
  assert.match(table, /<h3>Bills<\/h3>/);
  assert.equal((table.match(/inputmode="numeric"/g) || []).length, 2);

  const box = el(), total = el(), submit = el();
  const inputs = denominations.map((d, i) => {
    const input = el(), row = el();
    input.dataset.denom = d.key;
    input.closest = () => row;
    input.select = () => { input.selected = true; };
    return input;
  });
  box.querySelectorAll = sel => sel === "[data-denom]" ? inputs : [];
  box.children["#do-open"] = submit;
  c.root.children["#open-close"] = box;
  c.root.children["#open-total"] = total;
  c.denomTotal = () => 40;
  const ctx = {modes: [{is_cash: true}], denominations};
  c.bindDenom(ctx, "open");
  inputs[0].listeners.focus();
  assert(inputs[0].selected);
  inputs[0].onkeydown({key: "Enter", preventDefault() {}});
  assert.equal(document.activeElement, inputs[1]);
  inputs[1].value = "2";
  inputs[1].oninput();
  assert.equal(total.textContent, "$40.00");
  inputs[1].onkeydown({key: "Tab", shiftKey: true, preventDefault() {}});
  assert.equal(document.activeElement, inputs[0]);
  inputs[1].onkeydown({key: "Enter", preventDefault() {}});
  assert.equal(document.activeElement, submit);
  assert.deepEqual(JSON.parse(JSON.stringify(c.slipDetails(ctx, "open"))),
    {denomination_details: {"0.05": 0, "20": 2}});
  state.close.cashMode = "total";
  assert.equal(Object.keys(c.slipDetails(ctx, "close")).length, 0);

  const list = c.closeItems("cards", [1, 2, 3, 4].map(i => "<li>" + i + "</li>"), 1);
  assert.equal((list.match(/data-close-extra/g) || []).length, 3);
  assert.match(list, /<li>1<\/li>/);
  assert.match(c.closeMore("cards", 4, 1), /Show 3 more/);
  const listBox = el(), more = el(), extra = el();
  more.dataset.closeMore = "cards";
  extra.dataset.closeExtra = "cards";
  extra.hidden = true;
  listBox.querySelectorAll = sel => sel === "[data-close-more]" ? [more] : sel === "[data-close-extra]" ? [extra] : [];
  c.bindCloseLists(listBox);
  more.onclick();
  assert.equal(extra.hidden, false);
  more.onclick();
  assert.equal(extra.hidden, true);

  const link = el();
  document.links = [link];
  c.syncRegisterMenu();
  assert.equal(link.title, "Register open");
  assert(link.classList.contains("rs-menu-register-open"));
  state.boot.opening_status.status = "outdated";
  c.syncRegisterMenu();
  assert.equal(link.title, "Register closed");
  assert(link.classList.contains("rs-menu-register-closed"));

  const base = {
    kind: "Opening", register: "Till 1", store: "Example Outlet", company: "Example Company",
    address: ["100 Example Street"], cashier: "Casey <Cashier>", time: "2026-12-31 09:00",
    opening: "OPEN-1", currency: "CAD", has_denominations: true,
    denominations: [{label: "$20", count: 5, amount: 100}], counted: 100,
  };
  c.slip = base;
  await c.showRegisterSlip({pos_profile: "Till 1", kind: "Opening", entry: "OPEN-1"});
  assert.equal(calls[0].method, "retail_store.pos.register_slip.get_slip");
  let slip = document.host.innerHTML;
  for (const text of ["Register opening slip", "Till 1", "Example Outlet", "100 Example Street",
    "Casey &lt;Cashier&gt;", "2026-12-31 09:00", "OPEN-1", "Opening float", ">Print<", ">Close<"]) {
    assert(slip.includes(text), text);
  }
  document.host.querySelector("#rs-slip-print").onclick();
  assert.equal(printed, 1);
  assert(!document.body.classList.contains("rs-printing-register-slip"));
  document.host.querySelector("#rs-slip-close").onclick();
  assert.equal(document.host, null);

  c.slip = Object.assign({}, base, {
    kind: "Closing", closing: "CLOSE-1", expected: 200, counted: 198, difference: -2,
    payments: [{mode_of_payment: "Card", expected: 50, counted: 50}], cash_in: 20, cash_out: 10,
  });
  const head = el();
  c.addReprintButton(head);
  assert.equal(head.child.textContent, "Reprint last slip");
  await head.child.onclick();
  assert.deepEqual(JSON.parse(JSON.stringify(calls[calls.length - 1].args)), {pos_profile: "Till 1"});
  slip = document.host.innerHTML;
  for (const text of ["Register closing slip", "OPEN-1", "CLOSE-1", "Expected cash", "Counted cash",
    "short", "Card", "Cash in", "Cash out", "Cashier signature", "Manager signature"]) {
    assert(slip.includes(text), text);
  }
  c.window.print = () => { throw new Error("print failed"); };
  assert.throws(() => document.host.querySelector("#rs-slip-print").onclick(), /print failed/);
  assert(!document.body.classList.contains("rs-printing-register-slip"));
  c.slip = null;
  document.host.remove();
  await c.showRegisterSlip({pos_profile: "Till 1"});
  assert.equal(alerts.length, 1);
  c.call = async () => { throw new Error("network"); };
  await c.showRegisterSlip({pos_profile: "Till 1"});

  assert.match(css, /80mm/);
  assert.match(css, /body\.rs-printing-register-slip/);
})().catch(e => { console.error(e); process.exit(1); });
