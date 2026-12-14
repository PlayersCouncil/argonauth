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
  // With data-countdown-words="0 seconds|1 second|...|60 seconds" (the time said in the
  // page's own language, for each count), the sentence in its form's error list that gives
  // the wait ("Try again in 60 seconds") counts down with it. Only those words change, and
  // a screen reader is not told each second (they are taken out of the alert's announcing).
  // With data-countdown-done="You can try again now." as well, that is what the sentence
  // becomes at 0, in place of "Try again in 0 seconds" (U4-05).
  function countingWords(button, words) {
    var form = button.form;
    var phrase = words[words.length - 1];
    if (!form || !phrase) {
      return null;
    }
    var lists = form.querySelectorAll(".errorlist");
    for (var i = 0; i < lists.length; i++) {
      var walker = document.createTreeWalker(lists[i], NodeFilter.SHOW_TEXT);
      var node;
      while ((node = walker.nextNode())) {
        var at = node.nodeValue.indexOf(phrase);
        if (at >= 0) {
          var middle = node.splitText(at);
          middle.splitText(phrase.length);
          var span = document.createElement("span");
          span.setAttribute("aria-live", "off");
          span.textContent = phrase;
          middle.parentNode.replaceChild(span, middle);
          return span;
        }
      }
    }
    return null;
  }

  Array.prototype.forEach.call(document.querySelectorAll("button[data-countdown]"), function (button) {
    var label = button.textContent;
    var seconds = parseInt(button.dataset.countdown, 10);
    var until = Date.now() + 1000 * seconds;
    var words = button.dataset.countdownWords ? button.dataset.countdownWords.split("|") : [];
    var sentence = countingWords(button, words);
    // As wide from the start as its widest count, so that it does not change width (and
    // move what is beside it) every second (U2-04)
    button.textContent = label + " (" + seconds + ")";
    button.style.minWidth = button.getBoundingClientRect().width + "px";
    function tick() {
      var left = Math.max(0, Math.ceil((until - Date.now()) / 1000));
      if (sentence && words[left] !== undefined) {
        sentence.textContent = words[left];
      }
      if (left > 0) {
        button.disabled = true;
        button.textContent = label + " (" + left + ")";
        setTimeout(tick, 250);
      } else {
        button.disabled = false;
        button.textContent = label;
        if (sentence && button.dataset.countdownDone) {
          var item = sentence.closest("li") || sentence.parentNode;
          item.textContent = button.dataset.countdownDone;
        }
      }
    }
    tick();
  });

  // --- The "verify your email" page moves on by itself (M-06) ---------------------------
  // <div data-waiting-status="/accounts/confirm-email/status/">: while the tab is in view,
  // asks every few seconds (less often the longer it waits) whether the address has been
  // confirmed somewhere else, or this sign-up replaced; then reloads, and the page itself
  // carries on (to the app, if there was one). Nothing is asked while the tab is hidden; on
  // coming back into view it asks at once. For the first five minutes in view it asks at
  // least every 10 seconds, the time it takes to confirm in another browser (U4-17); after
  // that, every 30.
  (function () {
    var box = document.querySelector("[data-waiting-status]");
    if (!box || !window.fetch) {
      return;
    }
    var url = box.dataset.waitingStatus, delay = 3000, timer = null, done = false, since = Date.now();
    function later() {
      clearTimeout(timer);
      if (!done && document.visibilityState === "visible") {
        timer = setTimeout(ask, delay);
        delay = Math.min(Math.round(delay * 1.5), Date.now() - since < 300000 ? 10000 : 30000);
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
        since = Date.now();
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
    // Pressing it leaves the cursor in the box, at the place it was: on a phone, moving it
    // to the button closed the keyboard in the middle of typing a password (M2-06), and a
    // cursor sent back to the start made the rest of the password go in front (U3-06).
    // The place is noted as the press starts, while the box still has it. Only mousedown
    // keeps the focus where it is with a mouse; pointerdown does it for touch.
    var typing = null;
    function keepCursor(event) {
      if (document.activeElement === input) {
        if (!typing) {
          typing = { start: input.selectionStart, end: input.selectionEnd };
        }
        event.preventDefault();
      }
    }
    button.addEventListener("pointerdown", keepCursor);
    button.addEventListener("mousedown", keepCursor);
    button.addEventListener("click", function () {
      var showing = input.type === "text";
      var at = typing;
      typing = null;
      input.type = showing ? "password" : "text";
      button.textContent = showing ? words.show : words.hide;
      button.setAttribute("aria-pressed", showing ? "false" : "true");
      if (at) {
        input.focus();
        var put = function () {
          try { input.setSelectionRange(at.start, at.end); } catch (e) { /* not a text box */ }
        };
        put();
        setTimeout(put, 0); // some browsers move the cursor once more after a change of type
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
    // In a form with one password box (sign-in, Confirm It's You, and the like) the
    // message is about that password, and the password is what is typed next: the box
    // gets the cursor, described by the message so that a screen reader reads both. With
    // the cursor on the message instead, a phone's keyboard closed after every wrong
    // password and the box had to be tapped again (M3-04, M4). Anywhere else the message
    // itself is given the focus, so that a screen reader reads it and a keyboard starts
    // from it rather than from the top of the page (U-12).
    var form = whole.closest("form");
    var boxes = form ? form.querySelectorAll("input[type=password]") : [];
    whole.setAttribute("tabindex", "-1");
    if (boxes.length === 1) {
      var box = boxes[0];
      whole.id = whole.id || (box.id || "password") + "_form_error";
      var describedBy = box.getAttribute("aria-describedby");
      box.setAttribute("aria-describedby", describedBy ? whole.id + " " + describedBy : whole.id);
      box.focus({ preventScroll: true });
    } else {
      whole.focus({ preventScroll: true });
    }
    whole.scrollIntoView({ block: "center" });
  } else if (wrong) {
    wrong.focus();
    wrong.scrollIntoView({ block: "center" });
  }

  // Sign-in's first box takes the cursor on a computer, so that typing can start at once
  // and the first Tab does not land on the header (U-18). Not on a touch screen, where it
  // would open the keyboard over the page; not after an error, which has the cursor
  // already; and not if the person has already put the cursor somewhere.
  var firstBox = document.querySelector("main input#id_login");
  var nothingFocused = !document.activeElement || document.activeElement === document.body;
  if (firstBox && !whole && !wrong && nothingFocused &&
      window.matchMedia("(hover: hover) and (pointer: fine)").matches) {
    firstBox.focus({ preventScroll: true });
  }

  // On a phone the section list is folded behind one button that names the section shown
  // ("☰ Profile"); pressing it unfolds every section, as before (argonauth.css, .side.folded).
  // Unfolded, the seven sections took three rows, and with the header a third of a small
  // phone's first screen before the page's own heading (M2-02: 34% at 320x568). Wider
  // than a phone the button is not shown and the list is always open.
  (function () {
    var nav = document.querySelector("nav.side");
    var list = nav && nav.querySelector("ul");
    var here = nav && nav.querySelector("a[aria-current]");
    if (!list) {
      return;
    }
    var toggle = document.createElement("button");
    toggle.type = "button";
    toggle.className = "side-toggle";
    toggle.setAttribute("aria-expanded", "false");
    toggle.setAttribute("aria-controls", list.id);
    var icon = document.createElement("span");
    icon.className = "side-icon";
    icon.setAttribute("aria-hidden", "true");
    icon.textContent = "☰";
    // "Sections" said on the button, and a chevron, so that it reads as something that opens
    // (Ketura's Decision 19)
    var named = document.createElement("span");
    named.className = "side-label";
    named.textContent = (nav.dataset.sections || "") + ":";
    var chevron = document.createElement("span");
    chevron.className = "side-chevron";
    chevron.setAttribute("aria-hidden", "true");
    chevron.textContent = "\u25BE";
    toggle.appendChild(icon);
    toggle.appendChild(named);
    toggle.appendChild(document.createTextNode(here ? here.textContent : ""));
    toggle.appendChild(chevron);
    nav.insertBefore(toggle, list);
    nav.classList.add("folded");
    toggle.addEventListener("click", function () {
      var open = nav.classList.toggle("folded") === false;
      toggle.setAttribute("aria-expanded", open ? "true" : "false");
    });
  })();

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
  // the current section is brought into view. Never when the page came back with
  // something wrong: that scroll would carry the box just given the cursor back out of
  // sight on a small screen (M3-03). The error always wins.
  var current = document.querySelector(".side a[aria-current]");
  if (current && current.scrollIntoView && fromMenu !== "scrolled" && !whole && !wrong) {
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
