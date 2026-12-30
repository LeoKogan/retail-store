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
let host = null;
function makeHost() {
  const buttons = new Map();
  return {
    html: "",
    set innerHTML(v) { this.html = v; buttons.clear(); },
    get innerHTML() { return this.html; },
    querySelector(sel) {
      if (!this.html.includes('id="' + sel.slice(1) + '"')) return null;
      if (!buttons.has(sel)) buttons.set(sel, {focus() {}});
      return buttons.get(sel);
    },
    contains() { return false; },
    remove() { host = null; },
  };
}
const state = {
  boot: {pos_profile:"Register"}, cart:{name:"ACC-SINV-1", items:[{}]}, priced:{},
  cardWait:{transaction:"T1", amount:18.9, timedOut:true},
};
let rejectCall, resolveCall;
let calls = 0;
const c = {
  state, Date, setTimeout, clearTimeout,
  document:{
    activeElement:null,
    getElementById:()=>host,
    createElement:()=>makeHost(),
    body:{appendChild(h){host=h;}},
  },
  location:{search:"?view=history"},
  URLSearchParams,
  esc:v=>String(v == null ? "" : v),
  money:v=>"$" + Number(v).toFixed(2),
  setPageInert(){},
  cartPayload:()=>state.cart,
  call(){calls++; return new Promise((resolve,reject)=>{resolveCall=resolve;rejectCall=reject;});},
  cardTimeoutSeconds:v=>Number(v)||30,
  CARD_GRACE_MS:3000,
  render(){c.paintCardModal();},
  scheduleCardPoll(){},
  stopCardPoll(){},
};
vm.createContext(c);
vm.runInContext(
  extract("  async function restoreCardDraft()", "  async function boot()") +
  extract("  function paintCardModal()", "  function render()") +
  extract("  async function sendCardAgain()", "  async function markCardCancelled()"), c);

(async()=>{
  await c.restoreCardDraft();
  assert.equal(calls,0,"opening Sales history does not restore a card popup");
  c.paintCardModal();
  assert(host.innerHTML.includes("ACC-SINV-1"));
  assert(host.innerHTML.includes("$18.90"));
  assert(host.innerHTML.includes("Keep sale and open Sales history"));

  const failed=c.sendCardAgain();
  assert(host.innerHTML.includes("<h2>Waiting for card</h2>"));
  assert(host.innerHTML.includes("rs-card-dots"));
  assert(/id="card-cancel" disabled/.test(host.innerHTML));
  await c.sendCardAgain();
  assert.equal(calls,1);

  rejectCall(new Error("Could not check Helcim."));
  await failed;
  assert(host.innerHTML.includes("<h2>Card timed out</h2>"));
  assert(host.innerHTML.includes("Could not check Helcim."));
  assert(!host.innerHTML.includes(' disabled'));

  const resent=c.sendCardAgain();
  resolveCall({transaction:"T2",invoice:"ACC-SINV-1",status:"Pending",timeout_seconds:30});
  await resent;
  assert.equal(state.cardWait.transaction,"T2");
  assert(host.innerHTML.includes("<h2>Waiting for card</h2>"));
  console.log("card modal frontend tests passed");
})().catch(e=>{console.error(e);process.exit(1);});
