// Mocked frontend tests for open prices and per-line discounts.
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
const elements = {};
const root = {querySelector(sel) { return elements[sel] || (elements[sel] = {value:"", textContent:"", focus(){this.focused=true;}}); }};
const alerts = [], calls = [];
let reject = false;
const state = {boot:{user:"cashier@example.com", discount_limit:25}, cart:{items:[]}, priced:null, modal:null, page:"sell", stock:{}};
const c = {
  state, root, console,
  money: v => "$" + Number(v || 0).toFixed(2),
  esc: v => String(v == null ? "" : v),
  render(){}, registerIsOpen:()=>true, loadOpenClose(){},
  rsAlert: m => alerts.push(m),
  call: async (method,args) => {
    calls.push({method,args:JSON.parse(JSON.stringify(args || {}))});
    if (!method.endsWith(".price_cart")) throw new Error("Unexpected API call " + method);
    if (reject) throw new Error("Server refused discount");
    return {items:args.cart.items.map(i=>c.cartLineValues(i))};
  },
  cartPayload:()=>state.cart,
};
c.price = async () => { state.priced = await c.call("retail_store.pos.register.price_cart",{cart:state.cart}); };
vm.createContext(c);
vm.runInContext(
 extract("  const roundMoney", "  function preDiscountSubtotal") +
 extract("  async function addItem", "  async function doPark") +
 "\nObject.assign(this,{addItem,confirmOpenPrice,editCartLine,cartLineValues,lineDetail,lineAmount,lineDiscountTag,savingsLine,checkOpenPrices,hasZeroPrice,rememberStock,stockWarning});",
 c
);

(async()=>{
 // Stock: the line warns once the sale holds more than the store has, on any number of lines.
 const tote={item_code:"TOTE",qty:1};
 state.cart.items=[tote,{item_code:"TOTE",qty:1}];
 assert.equal(c.stockWarning(tote),""); // not known yet
 c.rememberStock([{item_code:"TOTE",stock_left:2},{item_code:"WRAP",stock_left:null}]);
 assert.equal(c.stockWarning(tote),"");
 tote.qty=2;
 assert.match(c.stockWarning(tote),/Only 2 left/);
 c.rememberStock([{item_code:"TOTE"}]); // an answer without stock keeps what was known
 assert.match(c.stockWarning(tote),/Only 2 left/);
 c.rememberStock([{item_code:"TOTE",stock_left:-1}]);
 assert.match(c.stockWarning(tote),/None left/);
 assert.equal(c.stockWarning({item_code:"WRAP",qty:5}),"");
 state.cart.items=[];

 const misc={item_code:"MISC",item_name:"Generic / Misc",rate:0,open_price:true};
 await c.addItem(misc);
 assert.equal(state.modal.type,"open-price");
 assert.equal(state.cart.items.length,0);
 assert.equal(calls.length,0);
 root.querySelector("#open-price-value").value="0";
 await c.confirmOpenPrice();
 assert.equal(state.cart.items.length,0);
 assert.match(root.querySelector("#open-price-err").textContent,/greater than 0/);
 state.modal=null; // Cancel
 assert.equal(state.cart.items.length,0);

 await c.addItem(misc);
 root.querySelector("#open-price-value").value="20";
 await c.confirmOpenPrice();
 assert.equal(state.modal,null);
 assert.equal(state.cart.items.length,1);
 assert.equal(state.cart.items[0].rate,20);
 assert.equal(c.hasZeroPrice(),false);

 await c.editCartLine(0,"discount","10");
 assert.equal(state.cart.items[0].discount_percentage,10);
 assert.equal(state.cart.items[0].line_discount_applied_by,"cashier@example.com");
 assert.equal(state.priced.items[0].rate,18);
 assert.match(c.lineAmount(state.priced.items[0]),/<s class="rs-original-price">\$20\.00<\/s>.*\$18\.00/);
 assert.match(c.lineDiscountTag(state.priced.items[0]),/−10% \/ −\$2\.00/);

 await c.editCartLine(0,"type","10","$");
 assert.equal(state.cart.items[0].line_discount_type,"$");
 assert.equal(state.cart.items[0].discount_amount,2);
 await c.editCartLine(0,"discount","3");
 assert.equal(state.priced.items[0].rate,17);

 await c.addItem({item_code:"TOTE",item_name:"Tote",rate:40,open_price:false});
 await c.editCartLine(1,"price","36");
 assert.equal(state.cart.items[1].rate,40);
 assert.equal(state.cart.items[1].discount_percentage,10);
 assert.equal(state.priced.items[1].price_list_rate,40);
 assert.equal(state.priced.items[1].rate,36);

 const detail=c.lineDetail(state.cart.items[1],1);
 assert.match(detail,/data-line-price/);
 assert.match(detail,/data-line-discount/);
 assert(!detail.includes("This discount will be applied to all items"));
 const modal=extract("  function modalView()","  function overlay(");
 assert.equal(src.split("This discount will be applied to all items").length-1,1);
 assert(modal.includes("This discount will be applied to all items"));
 assert.match(c.savingsLine({items:state.priced.items,discount_amount:2}),/Total savings.*\$9\.00/);

 await c.editCartLine(1,"discount","90");
 assert.match(alerts.pop(),/Max discount for your role is 25%/);
 state.boot.discount_limit=50; state.boot.discount_manager_override=false;
 await c.editCartLine(1,"discount","90");
 assert.equal(alerts.pop(),"Max discount for your role is 50%.");
 state.boot.discount_limit=25; state.boot.discount_manager_override=true;
 assert.equal(state.cart.items[1].discount_percentage,10);

 reject=true;
 await c.editCartLine(1,"discount","15");
 assert.equal(alerts.pop(),"Server refused discount");
 assert.equal(state.cart.items[1].discount_percentage,10);
 reject=false;

 await c.editCartLine(1,"discount","0");
 assert.equal(state.cart.items[1].line_discount_applied_by,undefined);
 assert.equal(c.lineDiscountTag(state.priced.items[1]),"");

 state.cart.items.push({item_code:"OLD",item_name:"Old parked item",qty:1,rate:0});
 state.priced=null;
 assert.equal(c.hasZeroPrice(),true);
 assert.equal(c.checkOpenPrices(),false);
 assert.match(alerts.pop(),/greater than 0/);
 assert(src.includes('id="pay" '));
 assert.match(src,/id="pay" [^\n]*hasZeroPrice\(\)[^\n]*disabled/);
 const css=fs.readFileSync(path.join(__dirname,"../public/css/web_register.css"),"utf8");
 const added=css.slice(css.indexOf("/* Line prices and discounts */"));
 assert(added.length>0);
 assert(!/#[0-9a-f]{3,8}\b(?![\w-])/i.test(added.replace(/#rs-register|#rs-dialog-host|#pay-amount|#new-cust/g,"")),"new styles must use theme variables");
 console.log("line pricing frontend tests passed");
})().catch(e=>{console.error(e);process.exit(1);});
