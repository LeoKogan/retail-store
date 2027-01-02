// Mocked frontend tests for register errors, discount display and closing review.
const fs = require("fs");
const path = require("path");
const vm = require("vm");
const assert = require("assert");
const src = fs.readFileSync(path.join(__dirname, "../public/js/web_register.js"), "utf8");
const dialog = fs.readFileSync(path.join(__dirname, "../public/js/web_dialog.js"), "utf8");
function extract(start, end) {
  const a = src.indexOf(start), b = src.indexOf(end, a + start.length);
  assert(a >= 0 && b > a, start + " / " + end);
  return src.slice(a, b);
}

let response;
const shown = [];
const fields = {};
const root = {querySelector(sel) { return fields[sel] || (fields[sel] = {value: "", textContent: ""}); }};
const state = {boot: {discount_limit: 25, discount_manager_override: true}, cart: {items: [{}]}, priced: null, modal: null};
const c = {
  state, root, console,
  money: v => "$" + Number(v || 0).toFixed(2),
  esc: v => String(v == null ? "" : v).replace(/</g, "&lt;"),
  fetch: async () => ({ok: !response.error, json: async () => response}),
  cartEmpty: () => !state.cart.items.length,
  cartPayload: () => state.cart,
  render() {},
  rsAlert: m => shown.push(m),
  lineDiscountInfo: () => ({amount: 8.4}),
  roundMoney: v => Math.round(v * 100) / 100,
  formatInvoiceTime: l => l.posting_date + " " + l.posting_time,
  csrf: "test",
};
c.window = {rsRegisterError: m => shown.push(m)};
vm.createContext(c);
vm.runInContext(
  extract("  function showRegisterError", "  const money =") +
  extract("  async function price()", "  function parkedKey()") +
  extract("  function saleDiscount", "  function cashRoundingLine") +
  extract("  function savingsLine", "  function displayedCartLine") +
  extract("  function discountLimitMessage", "  function zeroPriceLine") +
  extract("  async function applyDiscount", "  async function saveNewCustomer") +
  "const closeExpanded = {};\n" + extract("  function openPriceCloseView", "  function denomTable") +
  "\nObject.assign(this,{call,price,discountLine,savingsLine,discountLimitMessage,applyDiscount,openPriceCloseView});",
  c
);

(async () => {
  const server = "Max discount for your role is 25%.<br>Line 2 (TOTE) is discounted 30%.<BR />Line 3 is discounted 40%.";
  response = {error: true, _server_messages: JSON.stringify([JSON.stringify({message: server})])};
  await assert.rejects(c.call("test", {}), e => {
    assert.equal(e.message, "Max discount for your role is 25%.\nLine 2 (TOTE) is discounted 30%.\nLine 3 is discounted 40%.");
    return true;
  });
  assert.equal(shown.pop().split("\n").length, 3);

  // The footer changes only when the complete server response arrives.
  const old = {discount_amount: 0, taxes: []};
  state.priced = old;
  let release;
  c.fetch = () => new Promise(resolve => { release = resolve; });
  const pending = c.price();
  await Promise.resolve();
  assert.equal(state.priced, old);
  const priced = {discount_amount: 3.32, display_discount_amount: 3.16, taxes: [{tax_amount: 1.42}], items: [{}]};
  release({ok: true, json: async () => ({message: priced})});
  await pending;
  assert.equal(state.priced, priced);
  assert.match(c.discountLine(priced), /\$3\.16/);
  assert.doesNotMatch(c.discountLine(priced), /\$3\.32/);
  assert.match(c.savingsLine(priced), /\$11\.56/);
  assert.match(c.discountLine({discount_amount: 2}), /\$2\.00/);
  assert.equal(c.discountLine({discount_amount: 1, display_discount_amount: 0}), "");

  assert.equal(c.discountLimitMessage(25), "Max discount for your role is 25%. A manager is needed for a larger discount.");
  state.modal = {kind: "%"};
  root.querySelector("#disc-val").value = "30";
  await c.applyDiscount();
  assert.equal(root.querySelector("#disc-err").textContent, "Max discount for your role is 25%. A manager is needed for a larger discount.");
  state.boot = {discount_limit: 50, discount_manager_override: false};
  root.querySelector("#disc-val").value = "60";
  await c.applyDiscount();
  assert.equal(root.querySelector("#disc-err").textContent, "Max discount for your role is 50%.");

  const close = c.openPriceCloseView({open_price_sales: [{
    cashier: "a", cashier_name: "Alice", count: 2, total: 48,
    lines: [
      {invoice: "S1", posting_date: "2026-12-29", posting_time: "10:00", item_name: "<Misc>", qty: 2, price: 20, amount: 36},
      {invoice: "S2", posting_date: "2026-12-29", posting_time: "10:05", item_name: "Repair", qty: 1, price: 12, amount: 12}
    ]
  }]});
  for (const text of ["Misc / open-price sales", "Alice", "S1", "10:00", "&lt;Misc>", "$20.00", "$36.00", "2 open-price lines", "$48.00"]) {
    assert(close.includes(text), text);
  }
  assert.match(c.openPriceCloseView({}), /No misc/);
  assert(src.includes("openPriceCloseView(ctx)"));

  // Register notices are inserted into the page flow, including dialogs and rerenders.
  class Element {
    constructor(id) { this.id = id; this.children = []; this.parentNode = null; this.dataset = {}; this.textContent = ""; }
    get firstChild() { return this.children[0] || null; }
    appendChild(e) { e.remove(); this.children.push(e); e.parentNode = this; return e; }
    insertBefore(e, before) { e.remove(); const i = this.children.indexOf(before); this.children.splice(i < 0 ? this.children.length : i, 0, e); e.parentNode = this; }
    remove() { if (this.parentNode) { this.parentNode.children.splice(this.parentNode.children.indexOf(this), 1); this.parentNode = null; } }
    setAttribute(k, v) { this[k] = v; }
  }
  const register = new Element("rs-register"), body = new Element("body");
  let slot = new Element("slot"), modal = null, observer;
  register.querySelector = sel => sel === "[data-register-notice]" ? slot : null;
  const document = {
    body,
    createElement: () => new Element(),
    getElementById: id => id === "rs-register" ? register : null,
    querySelectorAll: () => modal ? [modal] : [],
  };
  const d = {
    document, window: {
      MutationObserver: class { constructor(fn) { observer = fn; } observe() {} disconnect() {} }
    },
    setTimeout: () => 1, clearTimeout() {},
  };
  vm.createContext(d);
  vm.runInContext(dialog, d);
  d.window.rsRegisterError("Refused\nLine 2");
  assert.equal(slot.children.length, 1);
  d.window.rsAlert("Refused\nLine 2");
  assert.equal(slot.children.length, 1);
  assert.equal(body.children.length, 0);
  slot = new Element("new-slot"); observer();
  assert.equal(slot.children.length, 1);
  modal = new Element("modal"); observer();
  assert.equal(modal.children.length, 1);
  assert.equal(slot.children.length, 0);
  modal.children[0].children[1].onclick();
  assert.equal(modal.children.length, 0);
  assert(!src.includes("rs-global-error"));

  // Sales tax: no tax-exempt choice, and nothing to pick when the store has one tax.
  const t = {state: {boot: {}, cart: {}, modal: {type: "tax"}}, esc: c.esc, overlay: html => html};
  vm.createContext(t);
  vm.runInContext(
    extract("  function taxTemplates", "  function taxLabel") + "function taxWindow() { const m = state.modal;\n" +
    extract('    if (m.type === "tax")', '    if (m.type === "cash")') + "}", t);
  t.state.boot.tax_templates = [{name: "GST - CG", title: "GST"}];
  assert.equal(t.taxName("GST 5%"), "<span>GST 5%</span>");
  t.state.boot.tax_templates.push({name: "HST - CG", title: "HST"});
  assert(t.taxName("GST 5%").includes('id="tax-pick"'));
  t.state.cart.taxes_and_charges = "GST - CG";
  assert(t.taxWindow().includes('value="GST - CG" selected'));
  assert(!t.taxWindow().includes('value=""'));
  t.state.cart.taxes_and_charges = undefined;
  assert(t.taxWindow().includes('<option value="" disabled selected>Choose a tax</option>'));
  assert(!/tax.?exempt<|>tax.?exempt/i.test(src));
  console.log("register follow-up frontend tests passed");
})().catch(e => { console.error(e); process.exit(1); });
