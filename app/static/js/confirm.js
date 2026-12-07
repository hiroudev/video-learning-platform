// Ask before submitting forms marked with data-confirm.
document.addEventListener("submit", function (e) {
  var msg = e.target.getAttribute("data-confirm");
  if (msg && !window.confirm(msg)) e.preventDefault();
});

// Copy the text of the element named by data-copy (e.g. the request prompt).
document.addEventListener("click", function (e) {
  var btn = e.target.closest("[data-copy]");
  if (!btn) return;
  var el = document.querySelector(btn.getAttribute("data-copy"));
  if (!el || !navigator.clipboard) return;
  var label = btn.lastChild.textContent;
  navigator.clipboard.writeText(el.textContent).then(function () {
    btn.lastChild.textContent = "コピーしました";
    setTimeout(function () { btn.lastChild.textContent = label; }, 1500);
  });
});

document.addEventListener("click", function (e) {
  if (e.target.closest("[data-print]")) window.print();
});
