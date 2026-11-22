/* Argonauth's only script. Hand-written, no dependencies, no build.
   Two jobs: the language picker acts when a language is chosen, and every
   "are you sure?" uses the site's own dialog, never the browser's. */
(function () {
  "use strict";

  // <select data-autosubmit>: choosing an option submits its form.
  document.addEventListener("change", function (event) {
    var el = event.target;
    if (el.matches && el.matches("select[data-autosubmit]") && el.form) {
      el.form.submit();
    }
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
