// Staff portal sidebar: collapsible groups for the Employee Side Bar.
(function () {
  var groups = [
    {
      id: "staff",
      title: "Staff Home",
      children: [
        ["Staff Home overview", "/staff", "staff"],
        ["My Shifts", "/manage-shifts", "shifts"],
        ["My Tasks", "/my-tasks", "tasks"],
        ["Block Time Off", "/block-time-off", "timeoff"],
        ["Clock In/Out", "/clock", "clock"],
        ["Sales Goals", "/sales-goals", "goals"]
      ]
    },
    {
      id: "pos",
      title: "Point of Sale",
      children: [
        ["Sell", "/register?view=sell", "sell"],
        ["Open/Close register", "/register?view=open", "open"],
        ["Cash management", "/register?view=cash", "cash"],
        ["Sales history", "/register?view=history", "history"],
        ["Customer display", "/register-display", "display"]
      ]
    },
    {
      id: "catalog",
      title: "Catalog",
      children: [
        ["Products", "/catalog?page=products", "products"],
        ["Promotions", "/catalog?page=promotions", "promotions"],
        ["Price books", "/catalog?page=pricebooks", "pricebooks"],
        ["Brands", "/catalog?page=brands", "brands"],
        ["Suppliers", "/catalog?page=suppliers", "suppliers"],
        ["Product tags", "/catalog?page=tags", "tags"],
        ["Product categories", "/catalog?page=categories", "categories"],
        ["Gift cards", "/catalog?page=giftcards", "giftcards"]
      ]
    },
    {
      id: "customers",
      title: "Customers",
      children: [
        ["Customer list", "/customers", "customers"]
      ]
    }
  ];

  function path() {
    return location.pathname.replace(/\/$/, "") || "/";
  }

  function activeKey() {
    var p = path();
    var q = new URLSearchParams(location.search);
    if (p === "/staff") return "staff";
    if (p === "/manage-shifts" || p === "/my-shifts") return "shifts";
    if (p === "/my-tasks") return "tasks";
    if (p === "/block-time-off") return "timeoff";
    if (p === "/clock") return "clock";
    if (p === "/sales-goals") return "goals";
    if (p === "/catalog") return q.get("page") || "products";
    if (p === "/customers") return "customers";
    if (p === "/register-display") return "display";
    if (p === "/register") return q.get("view") || "sell";
    return "";
  }


  function icon(name) {
    var paths = {
      staff: '<path d="M4 11l8-7 8 7v9H4z"/>',
      shifts: '<rect x="4" y="5" width="16" height="15" rx="2"/><path d="M8 3v4M16 3v4M4 10h16"/>',
      tasks: '<rect x="4" y="4" width="16" height="16" rx="2"/><path d="M8 12l3 3 5-6"/>',
      timeoff: '<rect x="4" y="5" width="16" height="15" rx="2"/><path d="M8 3v4M16 3v4M9 14h6"/>',
      clock: '<circle cx="12" cy="12" r="8"/><path d="M12 8v5l3 2"/>',
      goals: '<circle cx="12" cy="12" r="8"/><circle cx="12" cy="12" r="3"/>',
      pos: '<path d="M3 4h2l2.4 11h10.2L20 7H7"/><circle cx="9" cy="19" r="1.4"/><circle cx="17" cy="19" r="1.4"/>',
      sell: '<path d="M3 4h2l2.4 11h10.2L20 7H7"/><circle cx="9" cy="19" r="1.4"/><circle cx="17" cy="19" r="1.4"/>',
      open: '<rect x="4" y="10" width="16" height="10" rx="2"/><path d="M8 10V7a4 4 0 018 0v3"/>',
      cash: '<rect x="3" y="6" width="18" height="12" rx="2"/><circle cx="12" cy="12" r="2.5"/>',
      history: '<path d="M4 12a8 8 0 108-8"/><path d="M4 5v7h7"/><path d="M12 8v5l3 2"/>',
      display: '<rect x="3" y="5" width="18" height="12" rx="2"/><path d="M8 21h8M12 17v4"/>',
      catalog: '<path d="M4 8l8-4 8 4-8 4-8-4z"/><path d="M4 8v8l8 4 8-4V8"/>',
      products: '<path d="M4 8l8-4 8 4-8 4-8-4z"/><path d="M4 8v8l8 4 8-4V8"/>',
      promotions: '<path d="M4 12l8-8h8v8l-8 8z"/><circle cx="16" cy="8" r="1.2"/>',
      pricebooks: '<path d="M5 4h11a3 3 0 013 3v13H8a3 3 0 01-3-3z"/>',
      brands: '<path d="M4 12l8-8h8v8l-8 8z"/>',
      suppliers: '<path d="M3 7h11v10H3z"/><path d="M14 10h4l3 3v4h-7"/>',
      tags: '<path d="M4 12l8-8h8v8l-8 8z"/>',
      categories: '<path d="M4 6h16M4 12h16M4 18h16"/>',
      giftcards: '<rect x="3" y="8" width="18" height="12" rx="2"/><path d="M3 12h18M12 8v12"/>',
      customers: '<circle cx="9" cy="8" r="3"/><path d="M3 19c1-4 11-4 12 0"/>',
      account: '<circle cx="12" cy="8" r="3.5"/><path d="M5 20c1.5-4 12.5-4 14 0"/>'
    };
    var body = paths[name] || paths.account;
    return '<svg class="rs-acc-icon" viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">' + body + '</svg>';
  }

  function chevron() {
    return '<svg class="rs-acc-chevron" viewBox="0 0 24 24" aria-hidden="true"><path d="M9 6l6 6-6 6" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg>';
  }

  function build() {
    var side = document.querySelector(".web-sidebar");
    if (!side || side.querySelector(".rs-acc")) return;
    var current = activeKey();
    var wrap = document.createElement("div");
    wrap.className = "rs-acc";
    groups.forEach(function (group) {
      var open = group.children.some(function (c) { return c[2] === current; });
      var section = document.createElement("div");
      section.className = "rs-acc-group" + (open ? " open" : "");
      var btn = document.createElement("button");
      btn.type = "button";
      btn.className = "rs-acc-head";
      btn.setAttribute("aria-expanded", open ? "true" : "false");
      btn.innerHTML = chevron() + icon(group.id) + '<span>' + group.title + '</span>' + (group.id === 'pos' ? '<span class="rs-status-badge rs-pos-badge"></span>' : '');
      btn.onclick = function () {
        var willOpen = !section.classList.contains("open");
        wrap.querySelectorAll(".rs-acc-group").forEach(function (g) {
          g.classList.remove("open");
          var h = g.querySelector(".rs-acc-head");
          if (h) h.setAttribute("aria-expanded", "false");
        });
        if (willOpen) {
          section.classList.add("open");
          btn.setAttribute("aria-expanded", "true");
        }
      };
      var kids = document.createElement("div");
      kids.className = "rs-acc-children";
      group.children.forEach(function (item) {
        var a = document.createElement("a");
        a.href = item[1];
        a.innerHTML = icon(item[2]) + '<span>' + item[0] + '</span>';
        if (item[2] === "display") a.target = "_blank";
        if (item[2] === current) {
          a.className = "active";
          a.setAttribute("aria-current", "page");
        }
        kids.appendChild(a);
      });
      section.appendChild(btn);
      section.appendChild(kids);
      wrap.appendChild(section);
    });
    var account = document.createElement("a");
    account.className = "rs-acc-account";
    account.href = "/me";
    account.innerHTML = icon("account") + "<span>My Account</span>";
    if (path() === "/me") account.classList.add("active");
    wrap.appendChild(account);

    var items = side.querySelector(".sidebar-items");
    if (items) items.style.display = "none";
    side.appendChild(wrap);

    var column = document.querySelector(".sidebar-column");
    if (column && !document.querySelector(".rs-hamburger")) {
      var ham = document.createElement("button");
      ham.type = "button";
      ham.className = "rs-hamburger";
      ham.setAttribute("aria-label", "Menu");
      ham.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 7h16M4 12h16M4 17h16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"/></svg>';
      ham.onclick = function () { column.classList.toggle("rs-sidebar-open"); };
      var main = document.querySelector(".main-column") || document.body;
      main.insertBefore(ham, main.firstChild);
    }
  }

  function paintBadge() {
    var badge = document.querySelector(".rs-pos-badge");
    if (!badge) return;
    fetch("/api/method/retail_store.pos.register.get_boot", { credentials: "same-origin" })
      .then(function (res) { return res.json(); })
      .then(function (data) {
        var open = !!(data && data.message && data.message.shift);
        badge.textContent = open ? "Open" : "Closed";
        badge.classList.toggle("open", open);
        badge.classList.toggle("closed", !open);
      })
      .catch(function () {});
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", function () { build(); paintBadge(); });
  else build();
  paintBadge();
})();
