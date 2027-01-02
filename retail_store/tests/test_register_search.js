// Searching, scanning and choosing a customer on the Sell page, with a made-up server.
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
const soap = { item_code: "SOAP", item_name: "Soap", rate: 12 };
const mug = { item_code: "MUG", item_name: "Mug", rate: 28 };
const found = { "062012345678": [{ ...soap, exact: true }], "062087654321": [{ ...mug, exact: true }], "yycl-dst-0": [mug], lavender: [soap], "old-1": [{ ...soap, exact: false }], s: [soap, mug] };
const search = { value: "", select() { this.selected = true; } };
const box = { hidden: true, innerHTML: "", querySelectorAll: () => [] };
const added = [], alerts = [];
const c = {
  console, setTimeout, clearTimeout,
  state: { boot: { pos_profile: "Till" }, cart: {} },
  root: { querySelector: (sel) => ({ "#search": search, "#results": box }[sel] || null) },
  document: { addEventListener() {} },
  ensureOpeningCurrent: async () => true, openingLocked: () => false,
  call: async (method, args) => { await new Promise((r) => setTimeout(r, 5)); return found[args.query] || []; },
  addItem: async (item) => { added.push(item.item_code); },
  rsAlert: (m) => alerts.push(m), esc: String, money: String, picture: () => "",
};
vm.createContext(c);
vm.runInContext(
  extract("  // Product search.", "  function bindHistory()") +
  extract("  function likelyCash", "  function modalView()") +
  "Object.assign(this,{typeSearch,enterSearch,newCustomerFrom,likelyCash});", c
);
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
const scan = (code) => { search.value += code; c.typeSearch(); c.enterSearch(); };
const plain = (v) => JSON.parse(JSON.stringify(v));

(async () => {
  // Two scans without a pause: both are added, in order, and once.
  scan("062012345678");
  scan("062087654321");
  await wait(260);
  assert.deepEqual(added, ["SOAP", "MUG"]);
  assert.equal(search.value, "");

  // An unknown code stays selected, so the next scan replaces it.
  scan("999");
  await wait(30);
  assert.match(box.innerHTML, /No product found/);
  assert.equal(search.value, "999");
  assert(search.selected);

  // Part of a SKU is listed while it is typed. A full code is added without Enter.
  added.length = 0;
  search.value = "yycl-dst-0";
  c.typeSearch();
  await wait(230);
  assert.deepEqual(added, []);
  search.value = "062012345678";
  c.typeSearch();
  await wait(230);
  assert.deepEqual(added, ["SOAP"]);

  // The code of a product that isn't sold lists the others, and never adds one by itself.
  added.length = 0;
  scan("old-1");
  await wait(30);
  assert.deepEqual(added, []);
  assert.match(box.innerHTML, /data-add="SOAP"/);

  // Typing a word never adds by itself. Enter adds the only match.
  added.length = 0;
  search.value = "lavender";
  c.typeSearch();
  await wait(260);
  assert.deepEqual(added, []);
  c.enterSearch();
  await wait(30);
  assert.deepEqual(added, ["SOAP"]);

  // Something the store has none left of is marked, and can still be picked. A service has no stock.
  found.stock = [{ ...soap, stock_left: 0 }, { ...mug, stock_left: 3 }, { item_code: "WRAP", item_name: "Gift wrap", rate: 2, stock_left: null }];
  search.value = "stock";
  c.enterSearch();
  await wait(30);
  assert.equal(box.innerHTML.match(/None/g).length, 1);
  assert.match(box.innerHTML, /data-add="SOAP".*None left.*data-add="MUG".*3 in stock/s);

  // Several matches are listed, not guessed.
  search.value = "s";
  c.enterSearch();
  await wait(30);
  assert.deepEqual(added, ["SOAP"]);
  assert.match(box.innerHTML, /data-add="MUG"/);

  // A scan that fails while the next one is being typed is reported.
  search.value = "";
  scan("998");
  search.value = "06";
  c.typeSearch();
  await wait(30);
  assert.match(alerts.pop(), /998.*not added/);
  assert.equal(search.value, "06");

  assert.deepEqual(plain(c.newCustomerFrom("Ann Marie Lee")), { first: "Ann", last: "Marie Lee" });
  assert.deepEqual(plain(c.newCustomerFrom("403-555-0101")), { mobile: "403-555-0101" });
  assert.deepEqual(plain(c.newCustomerFrom("a@example.com")), { email: "a@example.com" });

  assert.deepEqual(plain(c.likelyCash(39.4)), [40, 50, 100]);
  assert.deepEqual(plain(c.likelyCash(12.6)), [15, 20, 50, 100]);
  assert.deepEqual(plain(c.likelyCash(20)), [50, 100]);
  console.log("register search tests passed");
})().catch((e) => { console.error(e); process.exit(1); });
