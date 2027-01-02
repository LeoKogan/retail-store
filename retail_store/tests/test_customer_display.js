// The customer's screen shows each product's picture, SKU and discount, and no staff controls.
const assert = require("assert");
const fs = require("fs");
const path = require("path");
const vm = require("vm");
const source = fs.readFileSync(path.join(__dirname, "../public/js/customer_display.js"), "utf8");

async function draw(cart) {
  let html = "", writes = 0, tick;
  const root = { dataset: {}, addEventListener() {}, set innerHTML(v) { html = v; writes++; } };
  vm.runInNewContext(source, {
    window: {},
    document: { getElementById: (id) => (id === "rs-display" ? root : null), hidden: false },
    localStorage: { getItem: () => null },
    location: {},
    setInterval: (fn) => { tick = fn; },
    clearInterval() {},
    fetch: async (url) => ({
      ok: true, status: 200,
      json: async () => ({ message: url.endsWith("get_boot") ? { pos_profile: "R1", company_name: "Shop" } : cart }),
    }),
  });
  await new Promise(setImmediate);
  await tick();
  return { html, writes };
}

(async () => {
  const line = { item_code: "TT-1", item_name: "Towel", qty: 2, rate: 13.13, price_list_rate: 26.25, amount: 26.26 };
  const sale = { grand_total: 20, taxes: [{ description: "GST @ 5.0", rate: 5, tax_amount: 1 }], can_join: true };

  let out = await draw({ ...sale, items: [{ ...line, image: "/files/t.png", promotion_title: "Christmas <50%>", discount_percentage: 50 }] });
  assert(out.html.includes('src="/files/t.png"') && out.html.includes("TT-1"));
  assert(out.html.includes('<s class="rs-original-price">$52.50</s><span class="rs-display-price">$26.26</span>'));
  assert(out.html.includes('rs-display-promo">Christmas &lt;50%&gt;<'));
  assert(!out.html.includes("rs-discount-row"));
  assert(out.html.includes("<span>GST 5%</span>"));
  assert(out.html.includes('id="rs-join-open"') && !out.html.includes("Hi, "));
  assert.strictEqual(out.writes, 1, "an unchanged sale is not drawn again");

  out = await draw({ ...sale, items: [{ ...line, discount_percentage: 50 }] });
  assert(out.html.includes('rs-display-promo">50% off<'));

  out = await draw({ ...sale, display_discount_amount: 5, discount_title: "Friends", items: [{ ...line, rate: 26.25, amount: 52.5 }] });
  assert(!out.html.includes("<s ") && !out.html.includes("rs-display-promo"));
  assert(out.html.includes('rs-discount-row"><span>Friends</span><span>−$5.00'));

  out = await draw({ ...sale, can_join: false, has_customer: true, customer_first_name: "Ana<", items: [line] });
  assert(out.html.includes("Hi, Ana&lt;!") && !out.html.includes("<button"));
  out = await draw({ ...sale, can_join: false, items: [line] });
  assert(!out.html.includes("rs-display-customer"));

  out = await draw({ items: [] });
  assert(out.html.includes("Welcome") && !out.html.includes("Subtotal"));
})().catch((e) => { console.error(e); process.exit(1); });
