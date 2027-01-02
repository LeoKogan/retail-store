/* "Add me to this sale" on the customer display: find yourself or fill in your details,
   typing on a keyboard that slides up. Details never stay on the screen once it closes. */
window.rsCustomerJoin = function (host, api) {
  const IDLE_MS = 60000, DONE_MS = 4000;
  const FIELDS = {
    contact: { label: "Phone number or email", keys: "text" },
    first_name: { label: "First name", keys: "name" },
    last_name: { label: "Last name", keys: "name" },
    email: { label: "Email", keys: "text" },
    phone: { label: "Phone number", keys: "number" },
  };
  const STEPS = { find: ["contact"], add: ["first_name", "last_name", "email", "phone"] };
  const esc = api.esc;
  let sale = null; // { pos_profile, sale_key } while open
  let step, values, active, shift, symbols, message, sending, timer, layout;

  function open(current) {
    sale = current;
    step = "find"; values = {}; message = ""; sending = false;
    pick("contact");
    host.hidden = false;
    draw();
    // Drawn below the edge first, so that it slides up.
    void host.offsetWidth;
    host.classList.add("open");
    wake();
  }
  function close() {
    if (!sale) return;
    clearTimeout(timer);
    sale = null; values = {}; layout = null;
    host.classList.remove("open");
    host.hidden = true;
    host.innerHTML = "";
  }
  function wake() {
    clearTimeout(timer);
    if (sale) timer = setTimeout(close, step === "done" ? DONE_MS : IDLE_MS);
  }
  function pick(field) {
    active = field;
    symbols = false;
    shift = FIELDS[field].keys === "name" && !values[field];
  }

  const key = (name, label, cls, aria) => `<button type="button" class="rs-key ${cls || ""}" data-key="${esc(name)}"${aria ? ` aria-label="${aria}"` : ""}>${esc(label)}</button>`;
  function keyboard() {
    const kind = FIELDS[active].keys;
    const rowOf = (text) => text.split("").map((c) => key(c, c)).join("");
    const back = key("back", "⌫", "wide", "Delete");
    const next = key("next", STEPS[step].indexOf(active) < STEPS[step].length - 1 ? "Next" : "Done", "wide primary");
    if (kind === "number") {
      return `<div class="rs-keys number">${["123", "456", "789"].map((r) => `<div>${rowOf(r)}</div>`).join("")}
        <div>${key("+", "+")}${key("0", "0")}${back}</div><div>${next}</div></div>`;
    }
    const letter = (text) => rowOf(shift ? text.toUpperCase() : text);
    const rows = symbols
      ? [rowOf("1234567890"), rowOf("-_.+@'&#"), rowOf("éèêëàâçîïôûùü") + back]
      : [(kind === "text" ? rowOf("1234567890") : ""), letter("qwertyuiop"), letter("asdfghjkl"),
        key("shift", "⇧", "wide" + (shift ? " on" : ""), "Capital letters") + letter("zxcvbnm") + back];
    const last = key("symbols", symbols ? "abc" : "é .-_", "wide") +
      (kind === "text" ? key("@", "@") + key(".", ".") + key(".com", ".com", "wide") + key(".ca", ".ca", "wide") : key("-", "-") + key("'", "'") + key(" ", "Space", "space")) + next;
    return `<div class="rs-keys">${rows.filter(Boolean).concat(last).map((r) => `<div>${r}</div>`).join("")}</div>`;
  }
  // Fields are read-only: the tablet's own keyboard stays away, and the browser never
  // suggests what the customer before this one typed. Keys of a real keyboard work too.
  function fieldHtml(name) {
    return `<label class="rs-join-field${name === active ? " active" : ""}"><span>${FIELDS[name].label}</span>
      <input type="text" readonly autocomplete="off" data-field="${name}" value="${esc(values[name] || "")}"></label>`;
  }
  function draw() {
    if (step === "done") {
      layout = null;
      host.innerHTML = `<div class="rs-join-panel"><div class="rs-join-done" role="status"><h2>${message}</h2><p>You’re on this sale.</p></div></div>`;
      return;
    }
    const adding = step === "add";
    host.innerHTML = `<div class="rs-join-panel" role="dialog" aria-modal="true" aria-labelledby="rs-join-title">
      <div class="rs-join-head"><h2 id="rs-join-title">${adding ? "Your details" : "Add me to this sale"}</h2>
        <button type="button" class="rs-btn" data-do="close">Cancel</button></div>
      <p class="rs-join-hint">${adding ? "All four are needed." : "Been here before? Type your phone number or email."}</p>
      <div class="rs-join-fields ${step}">${STEPS[step].map(fieldHtml).join("")}</div>
      <p class="rs-join-message" role="alert">${esc(message)}</p>
      <div class="rs-join-actions">
        <button type="button" class="rs-btn" data-do="${adding ? "find" : "add"}">${adding ? "Back" : "I’m new here"}</button>
        <button type="button" class="rs-btn primary" data-do="send"${sending ? " disabled" : ""}>${sending ? "One moment…" : adding ? "Add me" : "Find me"}</button>
      </div></div>
      <div class="rs-join-keyboard"></div>`;
    layout = null;
    refresh();
  }
  // Typing only changes the field and, when needed, the keys.
  function refresh() {
    host.querySelectorAll("[data-field]").forEach((el) => {
      const on = el.dataset.field === active;
      el.value = values[el.dataset.field] || "";
      el.parentNode.classList.toggle("active", on);
      if (on) el.scrollLeft = el.scrollWidth;
    });
    const wanted = [step, active, shift, symbols].join();
    if (wanted !== layout) {
      layout = wanted;
      host.querySelector(".rs-join-keyboard").innerHTML = keyboard();
    }
  }
  function say(text) {
    message = text;
    const box = host.querySelector(".rs-join-message");
    if (box) box.textContent = text;
  }

  function press(name) {
    if (sending || step === "done") return;
    const text = values[active] || "";
    if (name === "shift") shift = !shift;
    else if (name === "symbols") symbols = !symbols;
    else if (name === "next") {
      const at = STEPS[step].indexOf(active);
      if (at === STEPS[step].length - 1) { send(); return; }
      pick(STEPS[step][at + 1]);
    } else {
      const typed = name === "back" ? text.slice(0, -1) : (text + name).slice(0, 100);
      if (active === "phone" && /[^\d\s()+.-]/.test(typed)) return;
      values[active] = typed;
      // Names start with a capital letter, also after a space or a hyphen.
      shift = FIELDS[active].keys === "name" && /(^|[\s-])$/.test(typed);
      if (message) say("");
    }
    refresh();
  }
  async function send() {
    if (sending) return;
    const empty = STEPS[step].find((f) => !(values[f] || "").trim());
    if (empty) { pick(empty); refresh(); say("Enter your " + FIELDS[empty].label.toLowerCase() + "."); return; }
    const current = sale;
    sending = true; message = "";
    draw();
    let answer;
    try {
      const args = { ...current };
      STEPS[step].forEach((f) => { args[f] = values[f].trim(); });
      answer = await api.call("retail_store.pos.customer_join." + (step === "find" ? "find_me" : "add_me"), args);
    } catch (e) {
      answer = { error: "That didn’t work. Please ask the cashier to add you." };
    }
    if (sale !== current) return;
    sending = false;
    if (answer.joined) {
      const name = answer.first_name ? ", " + esc(answer.first_name) : "";
      message = (step === "find" ? "Welcome back" : "Thank you") + name + "!";
      values = {};
      step = "done";
      api.joined();
    } else if (answer.error) message = answer.error;
    else {
      const typed = values.contact;
      step = "add";
      values = { [typed.includes("@") ? "email" : "phone"]: typed };
      message = "We didn’t find you, so let’s add you.";
      pick("first_name");
    }
    draw();
    wake();
  }

  host.addEventListener("click", (e) => {
    if (!sale || !e.target.closest) return;
    wake();
    const pressed = e.target.closest("[data-key]");
    if (pressed) { press(pressed.dataset.key); return; }
    const field = e.target.closest(".rs-join-field");
    if (field) {
      e.preventDefault();
      pick(field.querySelector("[data-field]").dataset.field);
      refresh();
      return;
    }
    const action = (e.target.closest("[data-do]") || { dataset: {} }).dataset.do;
    if (action === "close") close();
    else if (action === "send") send();
    else if ((action === "add" || action === "find") && !sending) { step = action; message = ""; pick(STEPS[action][0]); draw(); }
  });
  document.addEventListener("keydown", (e) => {
    if (!sale || step === "done" || e.ctrlKey || e.metaKey || e.altKey) return;
    if (e.key === "Escape") { close(); return; }
    // Enter on a button presses that button.
    if (e.key === "Enter" && e.target.closest && e.target.closest("button")) return;
    const name = { Backspace: "back", Enter: "next" }[e.key] || (e.key.length === 1 ? e.key : null);
    if (!name) return;
    e.preventDefault();
    wake();
    press(name);
  });

  return {
    open, close,
    // The sale ended, or the cashier picked a customer: nothing left to join.
    update(key, canJoin) {
      if (sale && step !== "done" && !sending && (sale.sale_key !== key || !canJoin)) close();
    },
  };
};
