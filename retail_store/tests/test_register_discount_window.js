// Mocked frontend tests for the Add discount window.
const fs = require("fs"), path = require("path"), vm = require("vm"), assert = require("assert");
const src = fs.readFileSync(path.join(__dirname, "../public/js/web_register.js"), "utf8");
function extract(start, end) {
  const a = src.indexOf(start), b = src.indexOf(end, a + start.length);
  assert(a >= 0 && b > a, start + " / " + end);
  return src.slice(a, b);
}
const state = { boot: { discount_limit: 25 }, cart: { items: [] }, modal: null };
const error = { textContent: "", get value() { return typed; } }, alerts = [];
let typed = "", refuse = null, priced = 0;
const c = {
  state, root: { querySelector: () => error }, render() {}, rsAlert: (m) => alerts.push(m),
  price: async () => { priced++; if (refuse) throw new Error(refuse); },
  discountLimitMessage: (limit) => "Max " + limit + "%",
};
vm.createContext(c);
vm.runInContext(extract("  function typedDiscount()", "  async function saveNewCustomer") +
  "\nObject.assign(this,{typedDiscount,hasSaleDiscount,withoutPicked,withoutTyped,changeDiscount,applyDiscount});", c);
const open = (kind) => { state.modal = { type: "discount", kind: kind || "%" }; error.textContent = ""; };
const plain = (v) => JSON.parse(JSON.stringify(v));

(async () => {
  open(); typed = "10.00"; await c.applyDiscount();
  assert.equal(state.cart.additional_discount_percentage, 10);
  assert.equal(state.modal, null);
  assert.deepEqual(plain(c.typedDiscount()), { kind: "%", value: 10 });

  // A refusal keeps the window open with the reason, and the sale as it was. Add works again.
  open(); typed = "20"; refuse = "Register closed"; await c.applyDiscount();
  assert.equal(alerts.pop(), "Register closed");
  assert(state.modal);
  assert.equal(state.cart.additional_discount_percentage, 10);
  refuse = null; await c.applyDiscount();
  assert.equal(state.cart.additional_discount_percentage, 20);
  assert.equal(state.modal, null);

  // Nothing is sent for a value that can't be right.
  const sent = priced;
  for (const [kind, value] of [["%", ""], ["%", "-1"], ["%", "30"], ["%", "101"], ["$", "-5"]]) {
    open(kind); typed = value; await c.applyDiscount();
    assert(error.textContent, kind + value); assert(state.modal);
  }
  assert.equal(priced, sent);

  open("$"); typed = "5"; await c.applyDiscount();
  assert.deepEqual(plain(c.typedDiscount()), { kind: "$", value: 5 });

  // A promotion without a coupon keeps its own discount; the typed one goes beside it.
  state.cart = { items: [], pricing_rule: "P", additional_discount_percentage: 15 };
  assert.deepEqual(plain(c.typedDiscount()), { kind: "%", value: "" });
  open(); typed = "10"; await c.applyDiscount();
  assert.equal(state.cart.additional_discount_percentage, 15);
  assert.equal(state.cart.manual_sale_discount_percentage, 10);
  assert(c.hasSaleDiscount());

  // Each discount comes off on its own.
  state.cart.discount_log = JSON.stringify([{ source: "pricing_rule" }, { source: "manual" }]);
  const both = plain(state.cart);
  await c.changeDiscount(c.withoutPicked());
  assert.equal(state.cart.pricing_rule, null);
  assert.deepEqual(plain(c.typedDiscount()), { kind: "%", value: 10 });
  assert.deepEqual(plain(state.cart.discount_log), [{ source: "manual" }]);
  state.cart = both;
  await c.changeDiscount(c.withoutTyped());
  assert.equal(state.cart.additional_discount_percentage, 15);
  assert.equal(c.typedDiscount().value, "");
  state.cart = { coupon_code: "CFM10", pricing_rule: "P", additional_discount_percentage: 10 };
  await c.changeDiscount(c.withoutPicked());
  assert.equal(state.cart.coupon_code, "");
  assert.equal(state.cart.additional_discount_percentage, 10);
  await c.changeDiscount(c.withoutTyped());
  assert(!c.hasSaleDiscount());

  // A gift card can't be discounted: nothing is sent, and the window says why.
  const before = priced;
  state.cart = { items: [{ item_code: "GIFT-CARD", gift_card: "GC-1" }] };
  open(); typed = "10"; await c.applyDiscount();
  assert.match(error.textContent, /Gift cards can't be discounted/);
  assert(state.modal && !c.hasSaleDiscount());
  assert.equal(priced, before);
  console.log("register discount window: ok");
})().catch((e) => { console.error(e); process.exit(1); });
