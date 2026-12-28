// Clock landing page: only changes the default destination after signing in.
(function () {
  "use strict";
  if (window.location.pathname.replace(/\/+$/, "") !== "/login") return;

  function install() {
    if (!window.login || !window.login.login_handlers) return;
    var handlers = window.login.login_handlers;
    if (handlers.cgClockWrapped || typeof handlers[200] !== "function") return;
    handlers.cgClockWrapped = true;
    var original = handlers[200];

    handlers[200] = function (data) {
      var self = this;
      var args = arguments;
      var finished = false;
      function proceed() {
        if (finished) return;
        finished = true;
        return original.apply(self, args);
      }

      try {
        if (!data || (data.message !== "Logged In" && data.message !== "No App")) return proceed();
        var params = new URLSearchParams(window.location.search);
        if (params.get("redirect-to") || params.get("redirect_to") || data.redirect_to) return proceed();
        if (data.message === "No App") {
          try {
            if (window.localStorage.getItem("last_visited")) return proceed();
          } catch (e) {}
        }

        var controller = window.AbortController ? new AbortController() : null;
        var timer = setTimeout(function () {
          if (controller) controller.abort();
          proceed();
        }, 3000);

        fetch("/api/method/clock_login_destination", {
          method: "GET",
          credentials: "same-origin",
          cache: "no-store",
          headers: {"Accept": "application/json"},
          signal: controller ? controller.signal : undefined
        }).then(function (r) {
          if (!r.ok) throw new Error("Landing page unavailable");
          return r.json();
        }).then(function (result) {
          if (!finished && result.message && result.message.destination === "/clock") {
            data.home_page = "/clock";
          }
        }).catch(function () {
          // Keep Frappe's normal destination if the clock status is unavailable.
        }).finally(function () {
          clearTimeout(timer);
          proceed();
        });
      } catch (e) {
        return proceed();
      }
    };
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", install);
  else install();
})();
