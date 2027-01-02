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

let now = 1000000;
class FakeDate extends Date {
  constructor(...args) { if (args.length) super(...args); else super(now); }
  static now() { return now; }
}
let timers = new Map(), timerId = 0;
const listeners = {};
const elements = {};
function element(id) {
  const attrs = {};
  return {
    id: id || "", disabled: false, value: "", innerHTML: "", attrs,
    setAttribute(k,v) { attrs[k] = String(v); },
    getAttribute(k) { return k in attrs ? attrs[k] : null; },
    hasAttribute(k) { return k in attrs; },
    removeAttribute(k) { delete attrs[k]; },
    querySelectorAll() { return []; },
    remove() { if (elements[this.id] === this) delete elements[this.id]; },
    blur() {}, focus() {},
  };
}
for (const id of ["search", "tile", "pay", "customer", "discard-header"]) elements[id] = element(id);

const root = {
  addEventListener(type, fn) { listeners["root-" + type] = fn; },
  prepend(el) { elements[el.id] = el; },
  querySelector(sel) { return elements[sel.slice(1)] || null; },
  querySelectorAll() { return ["search","tile","pay","customer","discard-header"].map(id => elements[id]); },
};
const document = {
  visibilityState: "visible", activeElement: null,
  createElement() { return element(); },
  getElementById(id) { return elements[id] || null; },
  addEventListener(type, fn) { listeners[type] = fn; },
};
const window = {addEventListener(type, fn) { listeners[type] = fn; }};

function opening(status, extra) {
  return Object.assign({
    status, blocked: status === "outdated", opening: status === "closed" ? null : "OPEN-1",
    period_start_date: "2026-12-29 09:00:00", can_close: true, can_open: true,
    ms_to_midnight: 5000, message: status === "closed" ? "This register is closed." : "",
  }, extra || {});
}
let server = opening("ok");
let fail = false;
const calls = [], errors = [];
const state = {
  boot: {pos_profile:"Till", shift:{name:"OPEN-1"}, opening_status:opening("ok")},
  page:"sell", modal:null, cart:{items:[],payments:[]}, priced:null,
};
const c = {
  state, root, document, window, console, Date:FakeDate, csrf:"test",
  setTimeout(fn, delay) { const id=++timerId; timers.set(id,{fn,delay}); return id; },
  clearTimeout(id) { timers.delete(id); },
  esc: v => String(v == null ? "" : v),
  formatSiteDate: v => String(v).slice(0,10),
  registerIsOpen: () => !!(state.boot && state.boot.shift),
  cartEmpty: () => !state.cart.items.length,
  emptyCart: () => ({items:[],payments:[]}),
  showRegisterError: m => errors.push(m),
  showPayNotice() {},
  loadOpenClose() {},
  roundMoney: n => Number(n),
  async price() {}, rememberStock() {},
  rememberRegister() {},
  bootArgs: () => ({}),
  async fetch(url) {
    calls.push(url);
    if (fail) throw new Error("offline");
    if (url.endsWith(".get_boot")) {
      return {ok:true,json:async()=>({message:{pos_profile:"Till",shift:server.opening?{name:server.opening}:null,opening_status:Object.assign({},server)}})};
    }
    return {ok:true,json:async()=>({message:Object.assign({},server)})};
  },
};
c.renderRegister = () => c.paintOpeningLock();
vm.createContext(c);
vm.runInContext(
  extract("  // Opening status: begin", "  // Opening status: end") +
  extract("  async function addItem(item)", "  async function doPark()") +
  "\nfunction render(){ renderRegister(); }\n" +
  "Object.assign(this,{addItem,confirmOpenPrice,openingLocked,setOpeningStatus,paintOpeningLock,checkOpeningStatus,ensureOpeningCurrent});",
  c
);
const flush = () => new Promise(resolve => setImmediate(resolve));

(async () => {
  c.setOpeningStatus(opening("ok"));
  assert.equal(timers.size, 1);
  assert.equal([...timers.values()][0].delay, 5250);

  await c.addItem({item_code:"A",item_name:"A",rate:10});
  assert.equal(state.cart.items.length, 1);

  // A background tab doesn't poll when hidden.
  calls.length = 0;
  document.visibilityState = "hidden";
  listeners.visibilitychange();
  await flush();
  assert.equal(calls.length, 0);

  server = opening("outdated");
  document.visibilityState = "visible";
  listeners.visibilitychange();
  listeners.focus();
  await flush();
  assert.equal(calls.length, 1, "visibility and focus share or throttle checks");
  assert(c.openingLocked());
  assert.match(elements["rs-opening-banner"].innerHTML,
    /This register was opened on 2026-12-29 and must be closed before selling. Close register, then open a new one/);
  assert.match(elements["rs-opening-banner"].innerHTML, /data-opening-action="close"/);
  for (const id of ["search","tile","pay","customer"]) assert(elements[id].disabled, id);
  assert(!elements["discard-header"].disabled);

  await c.addItem({item_code:"B",rate:5});
  await c.addItem({item_code:"MISC",rate:0,open_price:true});
  assert.equal(state.cart.items.length, 1);
  assert.equal(state.modal, null);

  // A cashier using a colleague's register is told to ask a manager.
  c.setOpeningStatus(opening("outdated", {can_close:false}));
  c.paintOpeningLock();
  assert.doesNotMatch(elements["rs-opening-banner"].innerHTML, /data-opening-action="close"/);
  assert.match(elements["rs-opening-banner"].innerHTML, /Ask a Store Manager/);

  server = opening("closed");
  await c.checkOpeningStatus();
  assert(c.openingLocked());
  assert.match(elements["rs-opening-banner"].innerHTML, /<a[^>]+data-opening-action="open"/);

  // A new opening unlocks the register and clears the previous unfinished sale.
  server = opening("ok", {opening:"OPEN-2",period_start_date:"2026-12-30 09:00:00"});
  await c.checkOpeningStatus();
  assert(!c.openingLocked());
  assert(!elements.search.disabled);
  assert(!elements["rs-opening-banner"]);
  assert.equal(state.cart.items.length, 0);

  // Adding checks the server even before the browser notices a change.
  await c.addItem({item_code:"MISC",rate:0,open_price:true});
  assert.equal(state.modal.type, "open-price");
  elements["open-price-value"] = Object.assign(element("open-price-value"), {value:"12"});
  server = opening("outdated", {opening:"OPEN-2"});
  await c.confirmOpenPrice();
  assert.equal(state.cart.items.length, 0);

  server = opening("ok", {opening:"OPEN-3",period_start_date:"2026-12-30 10:00:00"});
  await c.checkOpeningStatus();
  state.modal = null;

  // Midnight locks the screen without waiting for user input.
  server = opening("outdated", {opening:"OPEN-3",period_start_date:"2026-12-30 10:00:00"});
  now += 6000;
  const timer = [...timers.values()][0];
  timers.clear();
  timer.fn();
  assert(c.openingLocked(), "locks locally at midnight");
  await flush();
  assert(c.openingLocked());

  server = opening("ok", {opening:"OPEN-4"});
  await c.checkOpeningStatus();
  fail = true;
  const before = state.cart.items.length;
  await c.addItem({item_code:"C",rate:4});
  assert.equal(state.cart.items.length, before, "no item is added when status cannot be checked");
  console.log("register opening client tests passed");
})().catch(e => { console.error(e); process.exit(1); });
