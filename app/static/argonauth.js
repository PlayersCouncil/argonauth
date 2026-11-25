/* Argonauth's only script. Hand-written, no dependencies, no build.
   Its jobs: the language picker acts when a language is chosen, a button can wait out
   a countdown, tables and password boxes are fitted out for phones (column names on
   each cell, Show / Hide), and every "are you sure?" uses the site's own dialog, never
   the browser's. */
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
    var seconds = parseInt(button.dataset.countdown, 10);
    var until = Date.now() + 1000 * seconds;
    // As wide from the start as its widest count, so that it does not change width (and
    // move what is beside it) every second (U2-04)
    button.textContent = label + " (" + seconds + ")";
    button.style.minWidth = button.getBoundingClientRect().width + "px";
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

  // Tables: each cell learns its column's heading, which the phone layout prints in
  // front of it (argonauth.css). A column whose heading is only for screen readers
  // ("Actions") gets none.
  Array.prototype.forEach.call(document.querySelectorAll("main table"), function (table) {
    var headings = Array.prototype.map.call(table.querySelectorAll("thead th"), function (th) {
      return th.querySelector(".visually-hidden") ? "" : th.textContent.trim();
    });
    Array.prototype.forEach.call(table.querySelectorAll("tbody tr"), function (row) {
      Array.prototype.forEach.call(row.children, function (cell, index) {
        if (headings[index] && cell.textContent.trim()) {
          cell.dataset.label = headings[index];
        }
      });
    });
  });

  // Every password box gets a Show / Hide button beside it. The words come from the
  // page (<body data-show data-hide>), so they are in the reader's language.
  var words = document.body.dataset;
  Array.prototype.forEach.call(document.querySelectorAll("main input[type=password]"), function (input) {
    var wrap = document.createElement("span");
    var button = document.createElement("button");
    wrap.className = "with-reveal";
    button.type = "button";
    button.className = "button secondary";
    button.textContent = words.show;
    button.setAttribute("aria-pressed", "false");
    button.setAttribute("aria-controls", input.id);
    input.parentNode.insertBefore(wrap, input);
    wrap.appendChild(input);
    wrap.appendChild(button);
    button.addEventListener("click", function () {
      var showing = input.type === "text";
      input.type = showing ? "password" : "text";
      button.textContent = showing ? words.show : words.hide;
      button.setAttribute("aria-pressed", showing ? "false" : "true");
    });
    // Never sent, or left on screen after sending, in the clear
    if (input.form) {
      input.form.addEventListener("submit", function () { input.type = "password"; });
    }
  });

  // <button data-copy="id-of-a-box" data-copied="Copied">: puts the box's text on the
  // clipboard and says so on the button for a moment.
  Array.prototype.forEach.call(document.querySelectorAll("button[data-copy]"), function (button) {
    var source = document.getElementById(button.dataset.copy);
    if (!source || !navigator.clipboard) {
      button.hidden = true; // nothing to copy with: the box can still be selected by hand
      return;
    }
    var label = button.textContent;
    button.addEventListener("click", function () {
      navigator.clipboard.writeText(source.value).then(function () {
        button.textContent = button.dataset.copied;
        setTimeout(function () { button.textContent = label; }, 2000);
      });
    });
  });

  // A form that came back with something wrong: the first wrong box is brought into view
  // and given the cursor, so that the message beside it is what a person (and a screen
  // reader) meets first. A message about the whole form is brought into view instead.
  var wrong = document.querySelector("main .field.has-error input, main .field.has-error select, main .field.has-error textarea");
  var whole = document.querySelector("main .errorlist.nonfield");
  if (whole) {
    whole.scrollIntoView({ block: "center" });
  } else if (wrong) {
    wrong.focus();
    wrong.scrollIntoView({ block: "center" });
  }

  // On a phone the section list sits above the page and fills much of a small screen:
  // after choosing a section from it, the new page's heading is brought up to the top, so
  // that what changed is in view (M2-02). Only when the heading would start low down.
  document.addEventListener("click", function (event) {
    if (event.target.closest && event.target.closest(".side a")) {
      try { sessionStorage.setItem("argonauth-from-menu", "1"); } catch (e) { /* storage refused */ }
    }
  });
  var fromMenu = false;
  try {
    fromMenu = sessionStorage.getItem("argonauth-from-menu") === "1";
    sessionStorage.removeItem("argonauth-from-menu");
  } catch (e) { /* storage refused */ }
  var heading = document.querySelector("main h1");
  if (fromMenu && heading && !whole && !wrong && window.matchMedia("(max-width: 46rem)").matches) {
    var top = heading.getBoundingClientRect().top;
    if (top > window.innerHeight / 3) {
      window.scrollTo(0, window.scrollY + top - 16);
      fromMenu = "scrolled";
    }
  }

  // The section list on a phone wraps; on anything in between that still scrolls it,
  // the current section is brought into view.
  var current = document.querySelector(".side a[aria-current]");
  if (current && current.scrollIntoView && fromMenu !== "scrolled") {
    current.scrollIntoView({ block: "nearest", inline: "nearest" });
  }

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
