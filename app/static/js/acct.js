/* The account menu in the header is a <details>: close it on a click outside or on Escape. */
(function () {
  "use strict";
  var menu = document.getElementById("acct");
  if (!menu) return;
  document.addEventListener("click", function (e) { if (menu.open && !menu.contains(e.target)) menu.open = false; });
  document.addEventListener("keydown", function (e) {
    if (e.key === "Escape" && menu.open) { menu.open = false; menu.querySelector("summary").focus(); }
  });
})();
