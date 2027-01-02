/* Scan a QR code or barcode with the camera, for computers and phones without a handheld scanner.
 * rsScan(box, onText) shows the camera in box and returns a function that stops it. */
(function () {
  const LIB = "/assets/frappe/node_modules/html5-qrcode/html5-qrcode.min.js"; // comes with Frappe
  let loading = null;
  function library() {
    if (window.Html5Qrcode) return Promise.resolve();
    if (!loading) loading = new Promise((resolve, reject) => {
      const script = document.createElement("script");
      script.src = LIB;
      script.onload = resolve;
      script.onerror = () => { loading = null; reject(new Error("The camera scanner could not be loaded.")); };
      document.head.appendChild(script);
    });
    return loading;
  }
  window.rsScan = function (box, onText) {
    let scanner = null, started = false, stopped = false;
    const release = () => { if (started) { started = false; scanner.stop().catch(() => {}); } };
    const stop = () => { stopped = true; release(); box.innerHTML = ""; };
    const fail = (message) => { if (!stopped) box.textContent = message; };
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      fail("The camera only works on a secure (https) address. Use a handheld scanner or type the number.");
      return stop;
    }
    box.innerHTML = '<div id="rs-scan-view" style="width:100%"></div>';
    library().then(() => {
      if (stopped) return;
      scanner = new window.Html5Qrcode("rs-scan-view");
      return scanner.start({ facingMode: "environment" }, { fps: 10, qrbox: 220 }, (text) => {
        if (stopped) return;
        stop();
        onText(text);
      }).then(() => { started = true; if (stopped) release(); });
    }).catch((e) => fail(/NotAllowed|Permission/i.test(String((e && e.name) || "") + String(e))
      ? "Allow the camera in your browser, then try again." : "The camera could not be started. Use a handheld scanner or type the number."));
    return stop;
  };
  // A printed gift certificate has a web address in its QR code, with the number as code=.
  window.rsCardNumber = function (text) {
    const found = String(text || "").match(/[?&]code=([^&#\s]+)/i);
    if (!found) return String(text || "").trim();
    try { return decodeURIComponent(found[1]).trim(); } catch (e) { return found[1]; }
  };
})();
