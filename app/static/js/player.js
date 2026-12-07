// Player: subtitles, speed, resume, chapters, transcript, materials and progress saving.
(function () {
  "use strict";
  var cfgEl = document.getElementById("player-config");
  var video = document.getElementById("player");
  if (!cfgEl || !video) return;
  var cfg = JSON.parse(cfgEl.textContent);
  var csrf = (document.querySelector('meta[name="csrf-token"]') || {}).content || "";

  function fmt(t) {
    t = Math.max(0, Math.round(t));
    var h = Math.floor(t / 3600), m = Math.floor((t % 3600) / 60), s = t % 60;
    var mm = (m < 10 ? "0" : "") + m, ss = (s < 10 ? "0" : "") + s;
    return h ? h + ":" + mm + ":" + ss : mm + ":" + ss;
  }

  // ---- subtitles & speed -------------------------------------------------
  var cc = document.getElementById("cc");
  function applyTrack() {
    var want = cc ? cc.value : "off";
    for (var i = 0; i < video.textTracks.length; i++) {
      var tr = video.textTracks[i];
      tr.mode = tr.language === want ? "showing" : "disabled";
    }
  }
  if (cc) {
    var savedCc = localStorage.getItem("vlp.cc");
    if (savedCc && cc.querySelector('option[value="' + savedCc + '"]')) cc.value = savedCc;
    cc.addEventListener("change", function () { localStorage.setItem("vlp.cc", cc.value); applyTrack(); });
    video.textTracks.addEventListener && video.textTracks.addEventListener("change", function () {
      // keep the select in step when the browser's own menu is used
      var showing = "off";
      for (var i = 0; i < video.textTracks.length; i++) if (video.textTracks[i].mode === "showing") showing = video.textTracks[i].language;
      if (cc.value !== showing) cc.value = showing;
    });
    applyTrack();
    video.addEventListener("loadedmetadata", applyTrack);
  }
  // Speed: the select offers common values; the keyboard (S / D) moves in 0.1 steps
  // like the "Video Speed Controller" extension. Odd values get their own option.
  var speed = document.getElementById("speed");
  var osd = document.getElementById("speed-osd"), osdTimer = null;
  var MIN_RATE = 0.1, MAX_RATE = 4;
  function label(r) { return (Math.round(r * 100) / 100) + "\u00d7"; }
  function showOsd(text) {
    if (!osd) return;
    osd.textContent = text; osd.hidden = false;
    clearTimeout(osdTimer);
    osdTimer = setTimeout(function () { osd.hidden = true; }, 1200);
  }
  function syncSelect(r) {
    if (!speed) return;
    var v = String(Math.round(r * 100) / 100);
    var opt = speed.querySelector('option[value="' + v + '"]');
    var custom = speed.querySelector("option[data-custom]");
    if (!opt) {
      if (!custom) { custom = document.createElement("option"); custom.dataset.custom = "1"; speed.appendChild(custom); }
      custom.value = v; custom.textContent = label(r); opt = custom;
    }
    speed.value = v;
  }
  function setRate(r, osdToo) {
    r = Math.min(MAX_RATE, Math.max(MIN_RATE, Math.round(r * 100) / 100));
    video.playbackRate = r;
    localStorage.setItem("vlp.speed", String(r));
    syncSelect(r);
    if (osdToo) showOsd(label(r));
  }
  var saved = parseFloat(localStorage.getItem("vlp.speed"));
  var startRate = saved >= MIN_RATE && saved <= MAX_RATE ? saved : 1;
  var lastOther = startRate !== 1 ? startRate : 1.5;  // R toggles between 1x and this
  if (speed) speed.addEventListener("change", function () { setRate(parseFloat(speed.value) || 1, true); });
  video.addEventListener("ratechange", function () { syncSelect(video.playbackRate); });
  video.addEventListener("loadedmetadata", function () { setRate(startRate, false); });
  setRate(startRate, false);

  // ---- fullscreen (the box, so the overlays stay visible) ------------------
  var playerBox = document.getElementById("player-box");
  function toggleFullscreen() {
    if (document.fullscreenElement) { document.exitFullscreen().catch(function () {}); return; }
    if (playerBox && playerBox.requestFullscreen) playerBox.requestFullscreen().catch(function () {});
    else if (video.webkitEnterFullscreen) video.webkitEnterFullscreen();
  }
  var fsBtn = document.getElementById("fullscreen");
  if (fsBtn) fsBtn.addEventListener("click", toggleFullscreen);
  video.addEventListener("dblclick", function (e) { e.preventDefault(); toggleFullscreen(); });

  // ---- keyboard ------------------------------------------------------------
  document.addEventListener("keydown", function (e) {
    if (e.ctrlKey || e.metaKey || e.altKey || e.isComposing) return;
    var tag = (e.target.tagName || "").toLowerCase();
    if (tag === "input" || tag === "textarea" || tag === "select" || e.target.isContentEditable) return;
    var k = e.key.toLowerCase();
    if (k === "s") { setRate(video.playbackRate - 0.1, true); }
    else if (k === "d") { setRate(video.playbackRate + 0.1, true); }
    else if (k === "r") {
      if (video.playbackRate !== 1) { lastOther = video.playbackRate; setRate(1, true); } else setRate(lastOther, true);
    }
    else if (k === "z") { video.currentTime = Math.max(0, video.currentTime - 10); showOsd("\u22120:10"); }
    else if (k === "x") { video.currentTime = Math.min(video.duration || cfg.duration, video.currentTime + 10); showOsd("+0:10"); }
    else if (k === "f") { toggleFullscreen(); }
    else if (k === "n" && window.vlpOpenFeedback) { window.vlpOpenFeedback(); }
    else if (k === "k" || (k === " " && e.target === document.body)) {
      if (video.paused) video.play().catch(function () {}); else video.pause();
    }
    else return;
    e.preventDefault();
  });

  // ---- start position / resume ---------------------------------------------
  var resumeBox = document.getElementById("resume");
  function seek(t, play) {
    video.currentTime = Math.max(0, Math.min(t, (video.duration || cfg.duration) - 0.5));
    if (play) video.play().catch(function () {});
  }
  video.addEventListener("loadedmetadata", function once() {
    video.removeEventListener("loadedmetadata", once);
    if (cfg.startAt !== null && cfg.startAt !== undefined) { seek(cfg.startAt, false); return; }
    if (cfg.resumeAt > 0 && resumeBox) {
      var txt = document.getElementById("resume-text");
      txt.textContent = txt.dataset.template.replace("__T__", fmt(cfg.resumeAt));
      resumeBox.hidden = false;
      document.getElementById("resume-yes").addEventListener("click", function () { resumeBox.hidden = true; seek(cfg.resumeAt, true); });
      document.getElementById("resume-no").addEventListener("click", function () { resumeBox.hidden = true; seek(0, true); });
      video.addEventListener("play", function () { resumeBox.hidden = true; }, { once: true });
    }
  });

  // ---- progress saving -----------------------------------------------------
  var ranges = [], segStart = null, last = null, saving = false, stopped = false;
  var stateEl = document.getElementById("save-state");
  function note(kind) {
    if (!stateEl) return;
    stateEl.textContent = stateEl.dataset[kind] || "";
    stateEl.className = "save-state" + (kind === "ok" ? "" : " status-error");
  }
  function closeSegment() {
    if (segStart !== null && last !== null && last > segStart) ranges.push([segStart, last]);
    segStart = null;
  }
  video.addEventListener("timeupdate", function () {
    var t = video.currentTime;
    if (video.paused || video.seeking) { last = t; return; }
    // a jump of more than ~2s (times playback rate) is a seek, not playback
    if (segStart === null || last === null || t < last || t - last > 2 * Math.max(1, video.playbackRate)) {
      closeSegment();
      segStart = t;
    }
    last = t;
  });
  video.addEventListener("seeking", closeSegment);
  video.addEventListener("pause", function () { closeSegment(); save(false); });
  video.addEventListener("ended", function () { closeSegment(); save(false); });

  function save(beacon) {
    if (!cfg.saveUrl || stopped) return;
    if (!video.paused) { closeSegment(); segStart = video.currentTime; last = segStart; }
    var payload = { gen: cfg.gen, resetGen: cfg.resetGen, buildId: cfg.buildId, position: video.currentTime, ranges: ranges, ts: Date.now() };
    if (!ranges.length && Math.abs((save.lastPos || 0) - video.currentTime) < 1) return;
    var sent = ranges; ranges = [];
    save.lastPos = video.currentTime;
    var body = JSON.stringify(payload);
    if (beacon) {
      fetch(cfg.saveUrl, { method: "POST", body: body, keepalive: true, credentials: "same-origin",
        headers: { "Content-Type": "application/json", "X-CSRF-Token": csrf } }).catch(function () {});
      return;
    }
    if (saving) { ranges = sent.concat(ranges); return; }
    saving = true;
    fetch(cfg.saveUrl, { method: "POST", body: body, credentials: "same-origin",
      headers: { "Content-Type": "application/json", "X-CSRF-Token": csrf } })
      .then(function (r) {
        if (r.status === 409 || r.status === 404) {
          stopped = true;
          return r.json().catch(function () { return {}; }).then(function (d) {
            note({ stale_build: "staleBuild", stale_reset: "staleReset", not_found: "gone" }[d.error] || "stale");
          });
        }
        if (!r.ok) throw new Error(r.status);
        note("ok");
      })
      .catch(function () { ranges = sent.concat(ranges); note("fail"); })
      .then(function () { saving = false; });
  }
  setInterval(function () { if (!video.paused) save(false); }, 10000);
  document.addEventListener("visibilitychange", function () { if (document.visibilityState === "hidden") { closeSegment(); save(true); } });
  window.addEventListener("pagehide", function () { closeSegment(); save(true); });

  // ---- chapters & transcript ---------------------------------------------
  var chapterBtns = Array.prototype.slice.call(document.querySelectorAll(".chapter-item"));
  var lines = Array.prototype.slice.call(document.querySelectorAll("#transcript .line"));
  var box = document.getElementById("transcript");
  var toCurrent = document.getElementById("to-current");
  var follow = true, autoScrolling = false, current = null;
  function jump(e) { seek(parseFloat(e.currentTarget.dataset.start), true); }
  chapterBtns.concat(lines).forEach(function (b) { b.addEventListener("click", jump); });
  if (box) {
    box.addEventListener("scroll", function () {
      if (autoScrolling) return;
      follow = false;
      if (toCurrent) toCurrent.hidden = false;
    });
  }
  if (toCurrent) toCurrent.addEventListener("click", function () { follow = true; toCurrent.hidden = true; scrollToCurrent(); });
  function scrollToCurrent() {
    if (!box || !current || box.offsetParent === null) return;
    autoScrolling = true;
    box.scrollTop = current.offsetTop - box.offsetTop - box.clientHeight / 3;
    setTimeout(function () { autoScrolling = false; }, 50);
  }
  video.addEventListener("timeupdate", function () {
    var t = video.currentTime, idx = -1;
    chapterBtns.forEach(function (b, i) { if (parseFloat(b.dataset.start) <= t + 0.2) idx = i; });
    chapterBtns.forEach(function (b, i) {
      var on = i === idx;
      b.classList.toggle("is-current", on);
      b.querySelector(".now").hidden = !on;
    });
    var cur = null;
    for (var i = 0; i < lines.length; i++) {
      if (parseFloat(lines[i].dataset.start) <= t + 0.1) cur = lines[i]; else break;
    }
    if (cur !== current) {
      if (current) current.classList.remove("is-current");
      current = cur;
      if (current) { current.classList.add("is-current"); if (follow) scrollToCurrent(); }
    }
  });

  // ---- tabs ------------------------------------------------------------------
  var tabs = Array.prototype.slice.call(document.querySelectorAll('[role="tab"]'));
  function select(tab) {
    tabs.forEach(function (t) {
      var on = t === tab;
      t.setAttribute("aria-selected", on ? "true" : "false");
      t.tabIndex = on ? 0 : -1;
      document.getElementById(t.getAttribute("aria-controls")).hidden = !on;
    });
    if (tab.id === "tab-transcript") { follow = true; scrollToCurrent(); }
  }
  tabs.forEach(function (tab, i) {
    tab.addEventListener("click", function () { select(tab); });
    tab.addEventListener("keydown", function (e) {
      var n = e.key === "ArrowRight" ? 1 : e.key === "ArrowLeft" ? -1 : 0;
      if (!n) return;
      var next = tabs[(i + n + tabs.length) % tabs.length];
      next.focus(); select(next);
    });
  });

  // ---- wide design: hide or show the series list -------------------------------
  var sideToggle = document.getElementById("side-toggle"), wWatch = document.getElementById("w-watch");
  if (sideToggle && wWatch) {
    var setSide = function (shown, focus) {
      wWatch.classList.toggle("is-side-hidden", !shown);
      sideToggle.setAttribute("aria-expanded", String(shown));
      sideToggle.querySelector("span").textContent = shown ? sideToggle.dataset.hide : sideToggle.dataset.show;
      try { localStorage.setItem("vlp.side", shown ? "1" : "0"); } catch (e) { /* private mode */ }
      if (focus) sideToggle.focus();
    };
    var savedSide = null;
    try { savedSide = localStorage.getItem("vlp.side"); } catch (e) { /* private mode */ }
    if (savedSide === "0") setSide(false, false);
    sideToggle.addEventListener("click", function () { setSide(wWatch.classList.contains("is-side-hidden"), true); });
  }

  // ---- materials ---------------------------------------------------------------
  var frameBox = document.getElementById("material-frame");
  if (frameBox) {
    var iframe = document.getElementById("material-iframe");
    document.querySelectorAll("[data-material]").forEach(function (b) {
      b.addEventListener("click", function () {
        iframe.src = b.dataset.material;
        iframe.title = b.dataset.title;
        document.getElementById("material-title").textContent = b.dataset.title;
        frameBox.hidden = false;
        frameBox.scrollIntoView({ behavior: "smooth", block: "start" });
      });
    });
    document.getElementById("material-close").addEventListener("click", function () {
      frameBox.hidden = true; iframe.src = "about:blank";
    });
  }

  // ---- learner voices: "about this moment" and the thanks card --------------
  function postJson(url, body) {
    return fetch(url, { method: "POST", credentials: "same-origin", body: JSON.stringify(body),
      headers: { "Content-Type": "application/json", "X-CSRF-Token": csrf } })
      .then(function (r) { return r.json().catch(function () { return {}; }).then(function (d) { d.status = r.status; return d; }); });
  }
  var panel = document.getElementById("fb-panel");
  if (panel && cfg.feedbackUrl) {
    var openBtn = document.getElementById("fb-open"), sendBtn = document.getElementById("fb-send");
    var body = document.getElementById("fb-body"), statusEl = document.getElementById("fb-status");
    var publicWrap = document.getElementById("fb-public-wrap"), publicBox = document.getElementById("fb-public");
    var kindBtns = panel.querySelectorAll(".fb-kind"), tagGroups = panel.querySelectorAll(".fb-tags");
    var fbState = { kind: null, at: 0, lang: "ja", wasPlaying: false };
    var currentLine = function (at) {
      // the subtitle line on screen, else the transcript line at that time
      for (var i = 0; i < video.textTracks.length; i++) {
        var tr = video.textTracks[i];
        if (tr.mode === "showing" && tr.activeCues && tr.activeCues.length) return { text: tr.activeCues[0].text, lang: tr.language };
      }
      var lines = document.querySelectorAll("#transcript .line"), hit = null;
      lines.forEach(function (l) { if (parseFloat(l.dataset.start) <= at + 0.01) hit = l; });
      return hit ? { text: hit.lastElementChild.textContent, lang: document.documentElement.lang === "zh-CN" ? "zh-CN" : "ja" } : null;
    };
    var currentChapter = function (at) {
      var hit = null;
      document.querySelectorAll("#chapters .chapter-item").forEach(function (c) { if (parseFloat(c.dataset.start) <= at + 0.01) hit = c; });
      return hit ? hit.children[1].textContent : "";
    };
    var refresh = function () {
      var hasTag = !!panel.querySelector('.fb-tags:not([hidden]) [aria-pressed="true"]');
      sendBtn.disabled = !fbState.kind || (fbState.kind !== "good" && !hasTag && !body.value.trim());
    };
    var setKind = function (kind) {
      fbState.kind = kind;
      kindBtns.forEach(function (b) { b.setAttribute("aria-pressed", String(b.dataset.kind === kind)); });
      tagGroups.forEach(function (g) { g.hidden = g.dataset.for !== kind; });
      body.placeholder = body.dataset["ph" + kind.charAt(0).toUpperCase() + kind.slice(1)] || "";
      publicWrap.hidden = kind !== "good";
      refresh();
    };
    var openPanel = function () {
      fbState.wasPlaying = !video.paused;
      video.pause();
      fbState.at = video.currentTime;
      var cc = document.getElementById("cc");
      var line = currentLine(fbState.at);
      fbState.lang = cc && cc.value === "off" ? "off" : (line ? line.lang : "ja");
      document.getElementById("fb-at").textContent = fmt(fbState.at);
      document.getElementById("fb-chapter").textContent = currentChapter(fbState.at);
      document.getElementById("fb-quote").textContent = line ? line.text : "";
      var att = document.getElementById("fb-attached");
      att.textContent = line ? att.dataset.template.replace("__W__", line.lang === "zh-CN" ? att.dataset.zh : att.dataset.ja) : att.dataset.none;
      document.getElementById("fb-paused").hidden = !fbState.wasPlaying;
      statusEl.textContent = "";
      panel.hidden = false;
      openBtn.setAttribute("aria-expanded", "true");
      (panel.querySelector('.fb-kind[aria-pressed="true"]') || kindBtns[0]).focus();
      panel.scrollIntoView({ behavior: "smooth", block: "nearest" });
    };
    var closePanel = function (resume) {
      panel.hidden = true;
      openBtn.setAttribute("aria-expanded", "false");
      openBtn.focus();
      if (resume && fbState.wasPlaying) video.play().catch(function () {});
    };
    var reset = function () {
      body.value = ""; publicBox.checked = false; fbState.kind = null;
      kindBtns.forEach(function (b) { b.setAttribute("aria-pressed", "false"); });
      panel.querySelectorAll(".fb-tags [data-tag]").forEach(function (t) { t.setAttribute("aria-pressed", "false"); });
      tagGroups.forEach(function (g) { g.hidden = true; });
      publicWrap.hidden = true; refresh();
    };
    window.vlpOpenFeedback = function () { if (panel.hidden) openPanel(); else closePanel(true); };
    openBtn.addEventListener("click", window.vlpOpenFeedback);
    document.getElementById("fb-close").addEventListener("click", function () { closePanel(true); });
    panel.addEventListener("keydown", function (e) { if (e.key === "Escape") { e.stopPropagation(); closePanel(true); } });
    kindBtns.forEach(function (b) { b.addEventListener("click", function () { setKind(b.dataset.kind); }); });
    panel.querySelectorAll(".fb-tags [data-tag]").forEach(function (t) {
      t.addEventListener("click", function () { t.setAttribute("aria-pressed", String(t.getAttribute("aria-pressed") !== "true")); refresh(); });
    });
    body.addEventListener("input", refresh);
    sendBtn.addEventListener("click", function () {
      var tags = [];
      panel.querySelectorAll('.fb-tags:not([hidden]) [aria-pressed="true"]').forEach(function (t) { tags.push(t.dataset.tag); });
      sendBtn.disabled = true;
      postJson(cfg.feedbackUrl, { gen: cfg.gen, buildId: cfg.buildId, source: "scene", kind: fbState.kind, at: fbState.at, lang: fbState.lang,
        tags: tags, body: body.value, allowPublic: publicBox.checked })
        .then(function (d) {
          if (d.ok) { reset(); statusEl.textContent = statusEl.dataset.sent; setTimeout(function () { closePanel(true); statusEl.textContent = ""; }, 1200); return; }
          statusEl.textContent = d.error === "empty" ? statusEl.dataset.empty : d.error === "too_many" ? statusEl.dataset.tooMany
            : d.error === "stale_build" ? statusEl.dataset.stale : statusEl.dataset.failed;
          refresh();
        })
        .catch(function () { statusEl.textContent = statusEl.dataset.failed; refresh(); });
    });
  }

  var doneCard = document.getElementById("done-card");
  if (doneCard && cfg.reactionsUrl) {
    var shown = false;
    var showDone = function () {
      if (shown) return;
      shown = true; doneCard.hidden = false;
      doneCard.scrollIntoView({ behavior: "smooth", block: "nearest" });
    };
    video.addEventListener("ended", showDone);
    var doneStatus = document.getElementById("done-status");
    doneCard.querySelectorAll("[data-reaction]").forEach(function (b) {
      b.addEventListener("click", function () {
        b.setAttribute("aria-pressed", String(b.getAttribute("aria-pressed") !== "true"));
        var kinds = [];
        doneCard.querySelectorAll('[data-reaction][aria-pressed="true"]').forEach(function (x) { kinds.push(x.dataset.reaction); });
        postJson(cfg.reactionsUrl, { gen: cfg.gen, kinds: kinds }).then(function (d) {
          if (!d.ok) doneStatus.textContent = doneStatus.dataset.failed;
        });
      });
    });
    document.getElementById("done-send").addEventListener("click", function () {
      var input = document.getElementById("done-body");
      if (!input.value.trim()) { input.focus(); return; }
      postJson(cfg.feedbackUrl, { gen: cfg.gen, buildId: cfg.buildId, source: "done", kind: "good", body: input.value,
        allowPublic: document.getElementById("done-public").checked })
        .then(function (d) {
          doneStatus.textContent = d.ok ? doneStatus.dataset.thanks
            : d.error === "stale_build" ? document.getElementById("fb-status").dataset.stale : doneStatus.dataset.failed;
          if (d.ok) input.value = "";
        });
    });
    document.getElementById("done-close").addEventListener("click", function () { doneCard.hidden = true; });
  }
})();
