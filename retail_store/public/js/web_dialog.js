(function () {
  function ensure() {
    var host = document.getElementById("rs-dialog-host");
    if (host) return host;
    host = document.createElement("div");
    host.id = "rs-dialog-host";
    document.body.appendChild(host);
    return host;
  }
  function openDialog(opts) {
    return new Promise(function (resolve) {
      var host = ensure();
      host.innerHTML = "";
      var overlay = document.createElement("div");
      overlay.className = "rs-overlay";
      var box = document.createElement("div");
      box.className = "rs-modal";
      var title = document.createElement("h2");
      title.textContent = opts.title || "Register";
      var msg = document.createElement("p");
      msg.textContent = opts.message || "";
      box.appendChild(title);
      if (!opts.prompt) box.appendChild(msg);
      var input = null;
      if (opts.prompt) {
        var label = document.createElement("label");
        label.className = "rs-dialog-label";
        label.textContent = opts.message || "Value";
        box.appendChild(label);
        input = document.createElement(opts.multiline ? "textarea" : "input");
        input.className = "form-control";
        input.value = opts.value || "";
        if (!opts.multiline) input.type = "text";
        box.appendChild(input);
      }
      var row = document.createElement("div");
      row.className = "rs-dialog-actions";
      function done(value) {
        host.innerHTML = "";
        resolve(value);
      }
      if (opts.confirm || opts.prompt) {
        var cancel = document.createElement("button");
        cancel.type = "button";
        cancel.className = "btn btn-default";
        cancel.textContent = "Cancel";
        cancel.onclick = function () { done(opts.prompt ? null : false); };
        row.appendChild(cancel);
      }
      var ok = document.createElement("button");
      ok.type = "button";
      ok.className = "btn btn-primary";
      ok.textContent = opts.okLabel || "OK";
      ok.onclick = function () {
        if (opts.prompt) done(input.value);
        else if (opts.confirm) done(true);
        else done(true);
      };
      row.appendChild(ok);
      box.appendChild(row);
      overlay.appendChild(box);
      host.appendChild(overlay);
      if (input) input.focus();
    });
  }
  var notice = null;
  var noticeTimer = null;
  var noticeObserver = null;

  function clearNotice() {
    clearTimeout(noticeTimer);
    if (noticeObserver) noticeObserver.disconnect();
    noticeObserver = null;
    if (notice) notice.remove();
    notice = null;
  }

  function placeNotice() {
    if (!notice) return;
    var register = document.getElementById("rs-register");
    if (!register) return;
    var dialogs = document.querySelectorAll("#rs-dialog-host .rs-modal, #rs-register .rs-overlay .rs-modal");
    var target = dialogs.length ? dialogs[dialogs.length - 1] :
      register.querySelector("[data-register-notice]") ||
      register.querySelector(".rs-pay-left") ||
      register.querySelector(".rs-page") || register;
    if (notice.parentNode !== target) target.insertBefore(notice, target.firstChild);
  }

  function showRegisterNotice(message, persistent) {
    message = String(message == null ? "" : message);
    if (notice && notice.firstChild.textContent === message) {
      persistent = persistent || notice.dataset.persistent === "1";
    } else {
      clearNotice();
      notice = document.createElement("div");
      notice.className = "rs-inline-notice";
      notice.setAttribute("role", "alert");
      var text = document.createElement("span");
      text.textContent = message;
      var dismiss = document.createElement("button");
      dismiss.type = "button";
      dismiss.className = "rs-link rs-notice-dismiss";
      dismiss.textContent = "Dismiss";
      dismiss.onclick = clearNotice;
      notice.appendChild(text);
      notice.appendChild(dismiss);
    }
    notice.dataset.persistent = persistent ? "1" : "0";
    clearTimeout(noticeTimer);
    placeNotice();
    if (!noticeObserver && window.MutationObserver) {
      noticeObserver = new window.MutationObserver(placeNotice);
      noticeObserver.observe(document.body, { childList: true, subtree: true });
    }
    if (!persistent) noticeTimer = setTimeout(clearNotice, 4000);
  }

  window.rsRegisterError = function (message) {
    showRegisterNotice(message, true);
  };
  // Clears a persistent register error once the cart is valid again.
  window.rsClearRegisterError = function () {
    if (notice && notice.dataset.persistent === "1") clearNotice();
  };

  window.rsAlert = function (message) {
    if (document.getElementById("rs-register")) {
      showRegisterNotice(message, false);
      return Promise.resolve(true);
    }
    var toast = document.createElement("div");
    toast.className = "rs-toast";
    toast.textContent = message;
    document.body.appendChild(toast);
    setTimeout(function () { toast.remove(); }, 4000);
    return Promise.resolve(true);
  };
  window.rsConfirm = function (message) {
    return openDialog({ message: message, confirm: true, title: "Please confirm" });
  };
  window.rsPrompt = function (message, value, multiline) {
    return openDialog({ message: message, prompt: true, value: value || "", multiline: !!multiline, title: "Enter a value" });
  };
})();
