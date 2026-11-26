/* The admin's only script of ours (Django's own are untouched). Hand-written, no build.
   Its job: on a phone or a small tablet the admin's lists are cards, one block per row
   (argonauth-admin.css), and each value there is printed with its column's name in front.
   The names are copied here from the list's headings into data-label, as the site's own
   tables are fitted out (argonauth.js). Without it the cards still read, unlabelled. */
(function () {
  "use strict";
  var table = document.getElementById("result_list");
  if (!table) {
    return;
  }
  // The heading of each column, by position. The first column (the check box for actions)
  // and any heading with no words get no label.
  var headings = Array.prototype.map.call(table.querySelectorAll("thead th"), function (th) {
    if (th.classList.contains("action-checkbox-column")) {
      return "";
    }
    var text = th.querySelector(".text");
    return (text ? text.textContent : th.textContent).trim();
  });
  Array.prototype.forEach.call(table.querySelectorAll("tbody tr"), function (row) {
    Array.prototype.forEach.call(row.children, function (cell, index) {
      if (headings[index] && !cell.hasAttribute("data-label")) {
        cell.setAttribute("data-label", headings[index]);
      }
    });
  });
})();
