/* First paint: nothing is drawn until the stylesheets are in, and a page is never left blank.

   Firefox paints bare text for an instant when the stylesheets are a moment late. So this
   script, the first thing in <head> and run before anything is drawn, hides the whole page
   (`hidden` on <html>), and argonauth.css, the last stylesheet, shows it again by its
   "first paint" rule. The hiding is done here and nowhere else: if this file does not
   arrive (a deploy caught half-way, with new file names), nothing is hidden, and the page
   is plain but readable whether or not the stylesheets came (audit S-17).

   If the stylesheet never arrives (a dropped request on a phone, a content blocker), this
   shows the page anyway, bare but usable: at once if a stylesheet fails, and after three
   seconds whatever happens.

   Loaded without `async` or `defer`, ahead of the stylesheets: it has to run before the
   first paint, and ahead of them it does not wait for them. */
(function () {
  "use strict";
  var root = document.documentElement;
  function show() {
    root.removeAttribute("hidden");
  }
  root.setAttribute("hidden", "");
  // "error" does not bubble, but it can be caught on the way down
  document.addEventListener("error", function (event) {
    if (event.target && event.target.tagName === "LINK" && event.target.rel === "stylesheet") {
      show();
    }
  }, true);
  // By "load" every stylesheet has either arrived or failed: there is nothing left to wait for
  window.addEventListener("load", show);
  setTimeout(show, 3000);
})();
