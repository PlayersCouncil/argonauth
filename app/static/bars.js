// The header's language picker (templates/_topbar.html), on every page of the site and
// in the admin. It is a <details>, which opens and closes on its own; this closes it as a
// menu is expected to: on Escape, on a click anywhere else, and when the keyboard leaves it.
(function () {
  "use strict";

  function opened() {
    return document.querySelector("details.lang[open]");
  }

  document.addEventListener("click", function (event) {
    var picker = opened();
    if (picker && !picker.contains(event.target)) {
      picker.open = false;
    }
  });

  document.addEventListener("focusin", function (event) {
    var picker = opened();
    if (picker && !picker.contains(event.target)) {
      picker.open = false;
    }
  });

  document.addEventListener("keydown", function (event) {
    var picker = opened();
    if (picker && event.key === "Escape") {
      picker.open = false;
      picker.querySelector("summary").focus();
    }
  });
})();
