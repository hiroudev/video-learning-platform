// Header search box: show a few matches while the learner types.
// Waits 250 ms after the last key, cancels the previous request, and skips while an IME is composing.
(function () {
  "use strict";
  const input = document.getElementById("site-q");
  const pop = document.getElementById("site-q-pop");
  if (!input || !pop) return;
  const form = input.form;
  const url = pop.dataset.url;
  let timer = 0, ctrl = null, last = null, active = -1, composing = false, shownFor = null;
  const current = () => input.value.trim().replace(/\s+/g, " ");

  const items = () => [...pop.querySelectorAll('[role="option"]')];
  function open(on) {
    // never wider than the room between the search box and the right edge of the window
    if (on) pop.style.maxWidth = Math.max(240, document.documentElement.clientWidth - form.getBoundingClientRect().left - 12) + "px";
    pop.hidden = !on;
    input.setAttribute("aria-expanded", on ? "true" : "false");
    if (!on) { setActive(-1); }
  }
  function setActive(i) {
    const list = items();
    list.forEach((el, k) => el.setAttribute("aria-selected", k === i ? "true" : "false"));
    active = i;
    if (i >= 0 && list[i]) { input.setAttribute("aria-activedescendant", list[i].id); list[i].scrollIntoView({block: "nearest"}); }
    else input.removeAttribute("aria-activedescendant");
  }
  async function run() {
    if (composing) return;
    const q = current();
    if (q === last) { if (q && shownFor === q) open(true); return; }
    last = q;
    if (ctrl) ctrl.abort();
    if (!q) { pop.innerHTML = ""; shownFor = null; open(false); return; }
    ctrl = new AbortController();
    try {
      const res = await fetch(url + "?q=" + encodeURIComponent(q), {signal: ctrl.signal, credentials: "same-origin"});
      if (!res.ok) { last = null; return; }
      const html = await res.text();
      if (composing || current() !== q) { last = null; return; }  // the learner kept typing: ask again later
      pop.innerHTML = html;   // server-rendered and escaped (templates/_suggest.html)
      shownFor = q;
      setActive(-1);
      open(document.activeElement === input);
    } catch (e) {
      if (e.name !== "AbortError") { last = null; open(false); }
    }
  }
  function schedule() { clearTimeout(timer); timer = setTimeout(run, 250); }

  input.setAttribute("role", "combobox");
  input.setAttribute("aria-autocomplete", "list");
  input.setAttribute("aria-controls", pop.id);
  input.setAttribute("aria-expanded", "false");
  input.setAttribute("autocomplete", "off");

  // the list on screen belongs to an older query as soon as the text changes: Enter then submits the form
  input.addEventListener("input", (e) => { setActive(-1); if (!e.isComposing && !composing) schedule(); });
  input.addEventListener("compositionstart", () => { composing = true; clearTimeout(timer); setActive(-1); });
  input.addEventListener("compositionend", () => { composing = false; schedule(); });
  input.addEventListener("focus", () => { if (pop.innerHTML.trim() && input.value.trim()) open(true); });
  input.addEventListener("keydown", (e) => {
    if (e.isComposing) return;
    const list = items();
    if (shownFor !== current() && (e.key === "ArrowDown" || e.key === "ArrowUp")) return;
    if (e.key === "ArrowDown" && list.length) { e.preventDefault(); if (pop.hidden) open(true); setActive((active + 1) % list.length); }
    else if (e.key === "ArrowUp" && list.length) { e.preventDefault(); setActive(active <= 0 ? list.length - 1 : active - 1); }
    else if (e.key === "Escape" && !pop.hidden) { e.preventDefault(); open(false); }
    else if (e.key === "Enter" && active >= 0 && list[active] && !pop.hidden && shownFor === current()) {
      e.preventDefault(); location.href = list[active].href;
    }
  });
  // close when focus or a click leaves the search box and its list
  document.addEventListener("pointerdown", (e) => { if (!form.contains(e.target)) open(false); });
  form.addEventListener("focusout", (e) => { if (!form.contains(e.relatedTarget)) open(false); });
})();
