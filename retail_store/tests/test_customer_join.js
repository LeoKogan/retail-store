// "Add me to this sale" on the customer display, and the register that picks the customer up.
const assert = require("assert");
const fs = require("fs");
const path = require("path");
const vm = require("vm");
const read = (name) => fs.readFileSync(path.join(__dirname, "../public/js", name), "utf8");
const plain = (v) => JSON.parse(JSON.stringify(v));
const settle = () => new Promise(setImmediate);

async function display() {
  const on = {}, sent = [], timers = new Map();
  let answer = {}, nextTimer = 0, joined = 0;
  const box = { textContent: "", innerHTML: "" };
  const host = {
    innerHTML: "", hidden: true, offsetWidth: 0, classList: { add() {}, remove() {} },
    addEventListener: (type, fn) => { on[type] = fn; },
    querySelector: () => box, querySelectorAll: () => [],
  };
  const window = {};
  vm.runInNewContext(read("customer_join.js"), {
    window,
    document: { addEventListener: (type, fn) => { on[type] = fn; } },
    setTimeout: (fn, ms) => { timers.set(++nextTimer, { fn, ms }); return nextTimer; },
    clearTimeout: (id) => timers.delete(id),
  });
  const join = window.rsCustomerJoin(host, {
    esc: (v) => String(v).replace(/</g, "&lt;"), joined: () => { joined++; },
    call: async (method, args) => { sent.push([method.split(".").pop(), plain(args)]); if (answer instanceof Error) throw answer; return answer; },
  });
  const type = (text) => [...text].forEach((key) => on.keydown({ key, preventDefault() {}, target: {} }));
  const click = (data) => on.click({ target: { closest: (sel) => (sel === "[" + Object.keys(data)[0].replace("key", "data-key").replace("do", "data-do") + "]" ? { dataset: data } : null) } });
  return { join, host, box, sent, timers, type, click, answers: (v) => { answer = v; }, joined: () => joined };
}

(async () => {
  const sale = { pos_profile: "R1", sale_key: "k1" };
  let d = await display();
  d.join.open(sale);
  assert(!d.host.hidden && d.host.innerHTML.includes("readonly"), "the tablet's own keyboard stays away");
  assert(d.box.innerHTML.includes('data-key="@"'));

  // Someone we know: only the first name comes back.
  d.type("4035550101");
  d.answers({ joined: true, first_name: "A<na" });
  d.click({ do: "send" });
  await settle();
  assert.deepStrictEqual(d.sent.pop(), ["find_me", { ...sale, contact: "4035550101" }]);
  assert(d.host.innerHTML.includes("Welcome back, A&lt;na!") && !d.host.innerHTML.includes("403"));
  assert.strictEqual(d.joined(), 1);
  d.join.update("k1", false); // the message stays a moment
  assert(!d.host.hidden);
  [...d.timers.values()][0].fn();
  assert(d.host.hidden && d.host.innerHTML === "");

  // Someone new: what was typed is kept, and all four fields are needed.
  d.join.open(sale);
  d.type("bo@example.com");
  d.answers({ joined: false });
  d.click({ do: "send" });
  await settle();
  d.type("bo");
  d.click({ do: "send" });
  assert.strictEqual(d.box.textContent, "Enter your last name.");
  assert.strictEqual(d.sent.length, 1);
  d.type("o"); // the last name is the field now
  d.click({ key: "next" });
  d.click({ key: "next" });
  d.type("58755x50188"); // no letters in a phone number
  d.answers({ error: "Check your phone number." });
  d.click({ do: "send" });
  await settle();
  assert.deepStrictEqual(d.sent[1], ["add_me", { ...sale, first_name: "bo", last_name: "o", email: "bo@example.com", phone: "5875550188" }]);
  assert(d.host.innerHTML.includes("Check your phone number."));

  // A refused call never shows the server's words, and the details go when the sale ends.
  d.answers(new Error("Customer CUST-1"));
  d.click({ do: "send" });
  await settle();
  assert(d.host.innerHTML.includes("ask the cashier") && !d.host.innerHTML.includes("CUST-1"));
  d.join.update("k1", true);
  assert(!d.host.hidden);
  d.join.update("k2", true);
  assert(d.host.hidden && !d.host.innerHTML);

  // The register takes the customer only when the sale can change, and only for its own sale.
  const src = read("web_register.js");
  const a = src.indexOf("  // Customer display: a customer can add"), b = src.indexOf("  // The register chosen on this computer. It ends", a);
  assert(a > 0 && b > a);
  const calls = [], applied = [];
  let found = { customer: "C1", customer_name: "Ana Silva" };
  const c = {
    csrf: "x", busy: false, root: { contains: () => true }, openingLocked: () => false,
    document: { hidden: false, activeElement: null, querySelector: () => null },
    cartEmpty: () => !c.state.cart.items.length,
    applyCustomer: async (...args) => { applied.push(args); c.state.cart.customer = args[0]; },
    fetch: async (url, o) => { calls.push([url.split(".").pop(), JSON.parse(o.body)]); return { ok: true, json: async () => ({ message: found }) }; },
    state: { boot: { pos_profile: "R1", customer: "Walk-in", shift: {} }, page: "sell", cart: { sale_key: "k1", customer: null, items: [], payments: [] } },
  };
  vm.createContext(c);
  vm.runInContext(src.slice(a, b) + "Object.assign(this,{takeJoinedCustomer,showEmptySale});", c);
  const cart = c.state.cart;
  for (const [change, undo] of [
    [() => { cart.payments = [{}]; }, () => { cart.payments = []; }],
    [() => { cart.customer = "C9"; }, () => { cart.customer = null; }],
    [() => { c.state.modal = {}; }, () => { c.state.modal = null; }],
    [() => { c.state.cardWait = {}; }, () => { c.state.cardWait = null; }],
    [() => { c.busy = true; }, () => { c.busy = false; }],
    [() => { c.state.page = "done"; }, () => { c.state.page = "sell"; }],
    [() => { c.document.activeElement = { id: "customer", value: "an", defaultValue: "", matches: () => true }; }, () => { c.document.activeElement = null; }],
  ]) {
    change();
    await c.takeJoinedCustomer();
    assert.deepStrictEqual([calls.length, applied.length], [0, 0], String(change));
    undo();
  }
  const asked = c.takeJoinedCustomer();
  c.state.cart = { ...cart, sale_key: "k2" }; // a new sale began meanwhile
  await asked;
  assert.strictEqual(applied.length, 0);
  c.state.cart = cart;
  await c.takeJoinedCustomer();
  assert.deepStrictEqual(applied, [["C1", "Ana Silva"]]);

  // A sale without products is shown once, and again after it had products.
  calls.length = 0;
  c.showEmptySale(); c.showEmptySale();
  cart.items.push({}); c.showEmptySale();
  cart.items.pop(); c.showEmptySale();
  assert.deepStrictEqual(calls.map((x) => x[0]), ["show_empty_sale", "show_empty_sale"]);
  assert.deepStrictEqual(calls[0][1], { pos_profile: "R1", sale_key: "k1", customer: "C1" });
})().catch((e) => { console.error(e); process.exit(1); });
