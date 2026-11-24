/* The way out for `<body hidden>` (layouts/base.html).

   The body is hidden until argonauth.css arrives, so that Firefox never paints bare text
   for an instant. If that stylesheet never arrives (a dropped request on a phone, a
   content blocker, a deploy caught half-way) the page would stay blank for good. This
   shows it anyway, bare but usable: at once if a stylesheet fails, and after three
   seconds whatever happens.

   Loaded `async`, ahead of the stylesheets: it must not wait for them, as argonauth.js does. */
(function () {
  "use strict";
  function show() {
    if (document.body) {
      document.body.removeAttribute("hidden");
    } else {
      document.addEventListener("DOMContentLoaded", show);
    }
  }
  function failed(link) {
    return link.rel === "stylesheet" && !link.sheet;
  }
  // "error" does not bubble, but it can be caught on the way down
  document.addEventListener("error", function (event) {
    if (event.target && event.target.tagName === "LINK" && event.target.rel === "stylesheet") {
      show();
    }
  }, true);
  // One that failed before this script ran
  window.addEventListener("load", function () {
    if (Array.prototype.some.call(document.querySelectorAll("head > link"), failed)) {
      show();
    }
  });
  setTimeout(show, 3000);
})();
