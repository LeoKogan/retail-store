(function () {
  const root = document.getElementById("rs-notifications");
  if (!root) return;
  const body = document.getElementById("rn-body");
  const csrf = root.dataset.csrf;

  function el(tag, attrs, text) {
    const node = document.createElement(tag);
    Object.assign(node, attrs || {});
    if (text != null) node.textContent = text;
    return node;
  }

  async function call(method, args) {
    const res = await fetch("/api/method/retail_store.staff_notifications." + method, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Frappe-CSRF-Token": csrf },
      body: JSON.stringify(args || {}),
    });
    let data = {};
    try { data = await res.json(); } catch (e) { /* show a general error below */ }
    if (!res.ok || data.exc) {
      let message = "Could not save or load your notifications.";
      try {
        const messages = JSON.parse(data._server_messages || "[]");
        if (messages.length) {
          const first = JSON.parse(messages[0]);
          message = first.message || message;
          message = new DOMParser().parseFromString(message, "text/html").body.textContent || message;
        }
      } catch (e) { /* keep the general error */ }
      throw new Error(message);
    }
    return data.message;
  }

  function checkbox(label, checked, disabled) {
    const wrap = el("label", { className: "rn-check" });
    const input = el("input", { type: "checkbox", checked: checked, disabled: disabled });
    wrap.append(input, document.createTextNode(label));
    return { wrap, input };
  }

  function render(data, notice) {
    body.replaceChildren();
    if (data.disabled) {
      body.append(el("div", { className: "alert alert-warning" }, "A manager has turned off your notifications."));
    }
    const contact = el("div", { className: "rn-card" });
    contact.append(el("div", {}, "Email: " + (data.email || "No email address on your account")));
    const mobileLabel = el("label", { className: "mt-3", htmlFor: "rn-mobile" }, "Mobile number for text messages");
    const mobile = el("input", {
      id: "rn-mobile", className: "form-control", type: "tel", autocomplete: "tel",
      value: data.mobile || "", disabled: data.disabled, maxLength: 30,
    });
    contact.append(mobileLabel, mobile);
    body.append(contact);

    const controls = [];
    if (!data.notifications.length) {
      body.append(el("p", {}, "There are no notifications available for your role."));
    }
    data.notifications.forEach((n) => {
      const card = el("div", { className: "rn-card" });
      const head = el("div", { className: "rn-head" });
      const on = checkbox("On", n.selected.length > 0, data.disabled);
      on.input.setAttribute("aria-label", n.name);
      head.append(el("strong", {}, n.name), on.wrap);
      card.append(head);
      if (n.description) card.append(el("div", { className: "rn-muted" }, n.description));
      const methods = el("div", { className: "rn-methods" });
      const inputs = {};
      n.allowed.forEach((m) => {
        const c = checkbox(m === "SMS" ? "Text message" : "Email", n.selected.includes(m), data.disabled);
        inputs[m] = c.input;
        methods.append(c.wrap);
        c.input.addEventListener("change", () => {
          on.input.checked = Object.values(inputs).some((i) => i.checked);
        });
      });
      on.input.addEventListener("change", () => {
        n.allowed.forEach((m, i) => { inputs[m].checked = on.input.checked && i === 0; });
      });
      card.append(methods);
      body.append(card);
      controls.push({ name: n.name, inputs });
    });

    const save = el("button", { type: "button", className: "btn btn-primary", disabled: data.disabled }, "Save");
    const status = el("div", { className: "rn-message" });
    status.setAttribute("role", "status");
    if (notice) status.textContent = notice;
    save.addEventListener("click", async () => {
      const choices = {};
      controls.forEach((c) => {
        choices[c.name] = Object.keys(c.inputs).filter((m) => c.inputs[m].checked);
      });
      save.disabled = true;
      status.textContent = "";
      try {
        const saved = await call("save_my_notifications", { choices: choices, mobile: mobile.value });
        render(saved, saved.warning || "Saved.");
      } catch (e) {
        status.textContent = e.message;
        save.disabled = false;
      }
    });
    body.append(save, status);
  }

  call("get_my_notifications").then((data) => render(data)).catch((e) => {
    body.textContent = e.message;
  });
})();
