/* Argonauth's only script. Hand-written, no dependencies, no build.
   Three jobs: the language picker acts when a language is chosen, a button can
   wait out a countdown, and every "are you sure?" uses the site's own dialog,
   never the browser's. */
(function () {
  "use strict";

  // <select data-autosubmit>: choosing an option submits its form.
  document.addEventListener("change", function (event) {
    var el = event.target;
    if (el.matches && el.matches("select[data-autosubmit]") && el.form) {
      el.form.submit();
    }
  });

  // <button data-countdown="60">Send Again</button>: disabled for that many seconds,
  // showing them run down ("Send Again (42)"), then itself again.
  Array.prototype.forEach.call(document.querySelectorAll("button[data-countdown]"), function (button) {
    var label = button.textContent;
    var until = Date.now() + 1000 * parseInt(button.dataset.countdown, 10);
    function tick() {
      var left = Math.ceil((until - Date.now()) / 1000);
      if (left > 0) {
        button.disabled = true;
        button.textContent = label + " (" + left + ")";
        setTimeout(tick, 250);
      } else {
        button.disabled = false;
        button.textContent = label;
      }
    }
    tick();
  });

  // <form data-confirm="Question?" data-confirm-button="Remove">: ask first.
  // The same two attributes on a submit button ask only when that button is used.
  var dialog = document.getElementById("confirm-dialog");
  if (!dialog || typeof dialog.showModal !== "function") {
    return; // a browser too old for <dialog>: nothing is asked
  }
  var message = dialog.querySelector("#confirm-message");
  var yes = dialog.querySelector("[data-confirm-yes]");
  var no = dialog.querySelector("[data-confirm-no]");
  var defaultYes = yes.textContent;
  var pending = null;

  document.addEventListener("submit", function (event) {
    var form = event.target;
    var button = event.submitter || null;
    var asks = button && button.dataset.confirm ? button : form;
    if (!asks.dataset.confirm || form.dataset.confirmed === "yes") {
      return;
    }
    event.preventDefault();
    pending = { form: form, submitter: button };
    message.textContent = asks.dataset.confirm;
    yes.textContent = asks.dataset.confirmButton || defaultYes;
    dialog.showModal();
    no.focus(); // the safe choice is the one Enter lands on
  });

  yes.addEventListener("click", function () {
    var go = pending;
    pending = null;
    dialog.close();
    if (go) {
      go.form.dataset.confirmed = "yes";
      if (go.submitter) {
        go.form.requestSubmit(go.submitter);
      } else {
        go.form.requestSubmit();
      }
    }
  });
  no.addEventListener("click", function () {
    pending = null;
    dialog.close();
  });
  dialog.addEventListener("close", function () {
    pending = null;
  });
})();
