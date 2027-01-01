// Tests the closing popup, cash drawer summary and slips in both cash count modes.
const fs = require("fs"), path = require("path"), vm = require("vm"), assert = require("assert");
const src = fs.readFileSync(path.join(__dirname, "../public/js/web_register.js"), "utf8");
function extract(start, end) {
  const a = src.indexOf(start), b = src.indexOf(end, a + start.length);
  assert(a >= 0 && b > a, start + " / " + end);
  return src.slice(a, b);
}
function element() {
  const children = {};
  return {
    innerHTML: "", value: "", children, listeners: {}, dataset: {},
    querySelector(sel) { return children[sel] || (children[sel] = element()); },
    querySelectorAll() { return []; },
    addEventListener() {}, focus() {}, remove() {},
    classList: {add() {}, remove() {}},
    after(node) { this.next = node; },
    prepend(node) { this.next = node; },
    get firstElementChild() { return {html: this.innerHTML}; },
  };
}
const box = element(), root = element(), header = element();
root.children["#open-close"] = box;
root.children[":scope > .rs-register-head"] = header;
const document = {
  body: {appendChild(node) { document.host = node; }},
  createElement: element,
  getElementById() { return null; },
  activeElement: null,
};
let context, closeCalls = [];
const state = {boot: {pos_profile: "Till 1", currency: "CAD", shift: {}},
  close: {counts: {"20": 2}, counted: {}, cashMode: "denom", note: ""}};
const c = {
  document, root, window: {}, console, state, closeExpandedFor: "OPEN-1", closeExpanded: {},
  esc: v => String(v == null ? "" : v).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/"/g, "&quot;"),
  money: v => "$" + Number(v || 0).toFixed(2),
  formatRegisterTime: v => v,
  saveCashPopup() {}, bindDenom() {}, bindCloseLists() {}, bindCashPopup() {}, bindCashCloseLink() {},
  cashPopupWrap: (body, footer) => body + footer,
  denomTable: () => "<div>Denominations</div>", openPriceCloseView: () => "",
  openingLocked: () => false, readParked: () => [], writeParked() {},
  forgetRegister() {}, updateRegisterMenu() {}, boot: async () => {}, rsAlert(m) { throw new Error(m); },
  slipDetails: () => ({}),
  call: async (method, args) => {
    if (method.endsWith("get_open_close_context")) return context;
    if (method.endsWith("cash.close_register")) {
      closeCalls.push(args);
      return context.blind_cash_count ?
        {pos_closing_entry: "CLOSE-1", blind_cash_count: true, counted_cash: 40} :
        {pos_closing_entry: "CLOSE-1"};
    }
    if (method.endsWith("get_slip")) return Object.assign({
      kind: "Closing", register: "Till 1", store: "Store", currency: "CAD",
      has_denominations: true, denominations: [{label: "$20", count: 2, amount: 40}],
      counted: 40,
    }, context.blind_cash_count ? {
      blind_cash_count: true,
      payments: [{mode_of_payment: "Cash", is_cash: true, counted: 40}],
    } : {
      expected: 198, difference: -158, cash_in: 20, cash_out: 10,
      payments: [{mode_of_payment: "Cash", is_cash: true, expected: 198, counted: 40, difference: -158}],
    });
    throw new Error(method);
  },
};
vm.createContext(c);
vm.runInContext(
  extract("  function closeItems", "  function closePaymentRows") +
  extract("  function closePaymentRows", "  function cardAcknowledgementView") +
  extract("  function cardAcknowledgementView", "  function denomTable") +
  extract("  function denomTotal", "  let cashRefreshSequence") +
  extract("  function countSubmittedView", "  function addReprintButton") +
  "\nObject.assign(this,{loadOpenClose});", c);
const cashBox = element();
c.find = sel => cashBox.querySelector(sel);
c.cashBox = cashBox;

(async () => {
  for (const blind of [true, false]) {
    context = {
      mode: "close", pos_opening_entry: "OPEN-1", pos_profile: "Till 1",
      denominations: [{key: "20", value: 20}],
      modes: [
        Object.assign({mode_of_payment: "Cash", is_cash: true}, blind ? {} : {expected_amount: 198}),
        {mode_of_payment: "Card", is_cash: false, expected_amount: 50},
      ],
      helcim_reconciliation: {available: false, register_total: 50, card_close_blocked: true,
        card_check_warning: "offline",
        card_check_issues: [{key: "offline", kind: "unavailable",
          warning: "A Store Manager must acknowledge this before closing."}]},
    };
    if (blind) context.blind_cash_count = true;
    else context.expected_total = 248;
    state.close.counts = {"20": 2};
    await c.loadOpenClose();
    const html = box.innerHTML;
    assert.match(html, /A Store Manager must acknowledge this before closing/);
    assert.match(html, /id="do-close" disabled/);
    if (blind) {
      assert.doesNotMatch(html, /Expected|Differences|cash-run-diff|\$198\.00|\$248\.00|-158/);
      assert.match(html, /\$40\.00/);
    } else {
      assert.match(html, /Expected/);
      assert.match(html, /\$198\.00/);
      assert.match(html, /\$248\.00/);
      assert.match(html, /cash-run-diff/);
    }

    await root.querySelector("#do-close").onclick();
    assert.equal(closeCalls[closeCalls.length - 1].cash_amounts.Cash, 40);
    assert.equal(box.querySelector(".rs-cash-popup-body").innerHTML.includes("Count submitted"), blind);
    const slip = document.host.innerHTML;
    if (blind) {
      assert.match(slip, /Count submitted/);
      assert.match(slip, /\$20 × 2/);
      assert.match(slip, /Counted cash/);
      assert.doesNotMatch(slip, /Expected|Difference|short|over|Cash in|Cash out|\$198\.00/);
      assert.match(header.next.html, /Count submitted.*\$40\.00/);
    } else {
      assert.doesNotMatch(slip, /Count submitted/);
      assert.match(slip, /Expected cash/);
      assert.match(slip, /\$158\.00 short/);
    }
    box.children[".rs-cash-popup-body"].innerHTML = "";

    c.ctx = blind ? {blind_cash_count: true, summary: {opening_float: 100}, movements: []} :
      {summary: {opening_float: 100, cash_sales: 118, pay_ins: 20, pay_outs: 10, deposits: 5,
        other: 3, expected_cash: 198}, movements: [], net_movement: 10};
    vm.runInContext(
      "var warningBox;\n" +
      "var showAllMovements=false;\n" +
      "var signedMoney=v=>money(v);\n" +
      "var badge=v=>v;\n" +
      "var formatInvoiceTime=v=>v;\n" +
      "var receiptLink=()=>'';\n" +
      "(function(box){\n" + extract("    function drawDetails()", "    function setError(field, message)") +
      "\ndrawDetails();})(cashBox);", c);
    const drawer = cashBox.querySelector("#cash-summary").innerHTML;
    const movements = cashBox.querySelector("#cash-movements").innerHTML;
    assert.match(drawer, /Opening float/);
    assert.match(drawer, /Close register/);
    if (blind) {
      assert.doesNotMatch(drawer, /Cash sales|Cash in|Cash out|Expected cash|Layaway|Other adjustments/);
      assert.doesNotMatch(movements, /Net total/);
    } else {
      assert.match(drawer, /Cash sales/);
      assert.match(drawer, /Expected cash in drawer/);
      assert.match(drawer, /\$198\.00/);
      assert.match(movements, /Net total/);
    }
  }
})().catch(e => { console.error(e); process.exit(1); });
