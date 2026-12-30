// Local frontend regression tests. All API calls are mocked.
const fs = require("fs");
const path = require("path");
const vm = require("vm");
const assert = require("assert");

const src = fs.readFileSync(path.join(__dirname, "../public/js/web_register.js"), "utf8");
function extract(start, end) {
  const a = src.indexOf(start), b = src.indexOf(end, a + start.length);
  assert(a >= 0 && b > a, start + " / " + end);
  return src.slice(a, b);
}
const store = new Map();
let calls = [], confirm = true, failDiscard = false, pendingPrice = null;
const state = {
  boot: {pos_profile: "Register", time_zone: "America/Edmonton", taxes_and_charges: "GST"},
  cart: null, parked: [], priced: null, modal: null, page: "sell",
};
const c = {
  state, Intl, console,
  Date: class extends Date {
    constructor(...args) { super(...(args.length ? args : ["2026-12-30T01:51:00Z"])); }
    static now() { return Date.parse("2026-12-30T01:51:00Z"); }
  },
  localStorage: {
    getItem: k => store.has(k) ? store.get(k) : null,
    setItem: (k, v) => store.set(k, String(v)),
  },
  deviceId: () => "device",
  render: () => {},
  root: {querySelector: () => ({value: "Parked tote"})},
  cartPayload: () => state.cart,
  rsConfirm: async () => confirm,
  rsAlert: message => { throw new Error(message); },
  showRegisterError: message => { throw new Error(message); },
  call: async (method, args) => {
    const name = method.split(".").pop();
    calls.push({name, args});
    if (name === "get_register_parked_times") {
      const times = {};
      for (const t of args.timestamps) {
        assert.equal(new Date(t).toISOString(), "2026-12-30T01:51:00.000Z");
        times[t] = "2026-12-29 18:51:00";
      }
      return times;
    }
    if (name === "price_cart") {
      if (pendingPrice) return pendingPrice;
      return {items: args.cart.items, grand_total: 10};
    }
    if (name === "discard_sale") {
      if (failDiscard) throw new Error("Cannot discard");
      return {ok: true};
    }
    throw new Error("Unexpected API call " + method);
  },
};
vm.createContext(c);
const run = code => vm.runInContext(code, c);
run(
  extract("  function emptyCart()", "  function deviceId()") +
  "const cartEmpty = () => !state.cart.items.length;\n" +
  extract("  async function price()", "  async function loadReturnSource()") +
  extract("  const DISPLAY_TIME_ZONE", "  function optionList") +
  extract("  async function doPark()", "  async function applyDiscount()")
);

(async () => {
  const other = {
    name: "park-other", items: [{item_code: "OTHER"}],
    parked_at: "2026-12-30T01:51:00Z",
  };
  const utc = "2026-12-30T01:51:00Z";
  run("writeParked")([other]);
  state.cart = run("emptyCart()");
  Object.assign(state.cart, {
    items: [{item_code: "TOTE", item_name: "Tote", qty: 1}],
    customer: "CUST", customer_name: "Customer One",
    coupon_code: "SAVE", pricing_rule: "RULE", pricing_rule_title: "Rule",
    additional_discount_percentage: 10, discount_amount: 2,
    discount_log: [{amount: 2}], remarks: "Note",
  });
  state.priced = {grand_total: 10};
  await run("doPark()");
  let parked = run("readParked()").find(p => p.name !== other.name);
  assert(parked);
  const rows = run("readParked()");
  rows.find(p => p.name === parked.name).parked_at = utc;
  run("writeParked")(rows);
  await run("refreshParked()");
  parked = state.parked.find(p => p.name === parked.name);
  assert.equal(run("formatParkedTime")(parked), "Dec 29, 6:51 PM");
  assert.equal(
    run("formatParkedTime")(parked),
    run("formatInvoiceTime")({posting_date: "2026-12-29", posting_time: "18:51:00"})
  );
  await run("refreshParked()");
  assert.equal(run("formatParkedTime")(state.parked[0]), "Dec 29, 6:51 PM");

  await run("doRetrieve")(parked.name);
  assert.equal(state.cart.parked_ref, parked.name);
  assert.equal(state.cart.coupon_code, "SAVE");
  // Simulate a remaining stored entry for the retrieved sale.
  run("writeParked")(run("readParked()").concat([parked]));

  confirm = false;
  await run("discardSale()");
  assert.equal(state.cart.items.length, 1);
  confirm = true;
  await run("discardSale()");

  const expected = run("emptyCart()");
  expected.taxes_and_charges = "GST";
  assert.deepEqual(JSON.parse(JSON.stringify(state.cart)), JSON.parse(JSON.stringify(expected)));
  assert.equal(state.priced, null);
  assert.equal(state.cart.customer, null);
  assert.equal(state.cart.coupon_code, "");
  assert(!state.cart.parked_ref);
  assert.deepEqual(Array.from(state.parked, p => p.name), ["park-other"]);
  assert.deepEqual(Array.from(run("readParked()"), p => p.name), ["park-other"]);

  // A pricing response that arrives after discarding must not restore totals.
  run("writeParked")([other, Object.assign({}, parked)]);
  await run("doRetrieve")(parked.name);
  let resolve;
  pendingPrice = new Promise(r => { resolve = r; });
  const pricing = run("price()");
  await run("discardSale()");
  resolve({items: [{item_code: "TOTE"}], grand_total: 10});
  await pricing;
  pendingPrice = null;
  assert.equal(state.cart.items.length, 0);
  assert.equal(state.priced, null);

  // Discard existing server drafts, but retain the cart if the server refuses.
  state.cart = Object.assign(run("emptyCart()"), {name: "SINV-DRAFT", items: [{item_code: "TOTE"}]});
  failDiscard = true;
  await assert.rejects(run("discardSale()"), /Cannot discard/);
  assert.equal(state.cart.items.length, 1);
  failDiscard = false;
  await run("discardSale()");
  assert.equal(state.cart.items.length, 0);
  assert(calls.some(x => x.name === "discard_sale" && x.args.name === "SINV-DRAFT"));
  assert.deepEqual(Array.from(run("readParked()"), p => p.name), ["park-other"]);
  console.log("Parked sale time and discard tests passed");
})().catch(e => { console.error(e); process.exit(1); });
