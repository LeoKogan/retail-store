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
      box.appendChild(msg);
      var input = null;
      if (opts.prompt) {
        input = document.createElement(opts.multiline ? "textarea" : "input");
        input.className = "form-control";
        input.value = opts.value || "";
        if (!opts.multiline) input.type = "text";
        box.appendChild(input);
      }
      var row = document.createElement("div");
      row.className = "row";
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
  window.rsAlert = function (message) {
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
