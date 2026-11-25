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

  // --- The "verify your email" page moves on by itself (M-06) ---------------------------
  // <div data-waiting-status="/accounts/confirm-email/status/">: while the tab is in view,
  // asks every few seconds (less often the longer it waits) whether the address has been
  // confirmed somewhere else, or this sign-up replaced; then reloads, and the page itself
  // carries on (to the app, if there was one). Nothing is asked while the tab is hidden; on
  // coming back into view it asks at once.
  (function () {
    var box = document.querySelector("[data-waiting-status]");
    if (!box || !window.fetch) {
      return;
    }
    var url = box.dataset.waitingStatus, delay = 3000, timer = null, done = false;
    function later() {
      clearTimeout(timer);
      if (!done && document.visibilityState === "visible") {
        timer = setTimeout(ask, delay);
        delay = Math.min(Math.round(delay * 1.5), 30000);
      }
    }
    function ask() {
      fetch(url, { credentials: "same-origin", headers: { Accept: "application/json" }, cache: "no-store" })
        .then(function (response) { return response.ok ? response.json() : null; })
        .then(function (answer) {
          if (answer && answer.state && answer.state !== "waiting") {
            done = true;
            window.location.reload();
          } else {
            later();
          }
        }, later);
    }
    document.addEventListener("visibilitychange", function () {
      if (document.visibilityState === "visible") {
        delay = 3000;
        ask();
      } else {
        clearTimeout(timer);
      }
    });
    later();
  })();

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
    // Pressing it leaves the cursor where it was: on a phone, moving it to the button
    // closed the keyboard in the middle of typing a password (M2-06)
    var typing = false;
    button.addEventListener("pointerdown", function (event) {
      if (document.activeElement === input) {
        typing = true;
        event.preventDefault();
      }
    });
    button.addEventListener("click", function () {
      var showing = input.type === "text";
      var start = input.selectionStart, end = input.selectionEnd;
      input.type = showing ? "password" : "text";
      button.textContent = showing ? words.show : words.hide;
      button.setAttribute("aria-pressed", showing ? "false" : "true");
      if (typing) {
        typing = false;
        input.focus();
        try { input.setSelectionRange(start, end); } catch (e) { /* not a text box */ }
      }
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
    function say(words) {
      button.textContent = words;
      setTimeout(function () { button.textContent = label; }, words === button.dataset.copied ? 2000 : 6000);
    }
    button.addEventListener("click", function () {
      navigator.clipboard.writeText(source.value).then(function () {
        say(button.dataset.copied);
      }, function () {
        // The browser refused (no permission, an embedded browser): the text is selected
        // instead, and the button says how to copy it, rather than nothing happening (U2-07)
        source.focus();
        source.select();
        say(button.dataset.copyRefused || label);
      });
    });
  });

  // A form that came back with something wrong: the first wrong box is brought into view
  // and given the cursor, so that the message beside it is what a person (and a screen
  // reader) meets first. A message about the whole form is brought into view instead.
  var wrong = document.querySelector("main .field.has-error input, main .field.has-error select, main .field.has-error textarea");
  var whole = document.querySelector("main .errorlist.nonfield");
  if (whole) {
    // Given the focus too, so that a screen reader reads it and a keyboard starts from it
    // rather than from the top of the page (U-12)
    whole.setAttribute("tabindex", "-1");
    whole.focus({ preventScroll: true });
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
