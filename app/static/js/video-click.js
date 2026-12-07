/* Click on the picture of a video to play or pause it, as on common video sites.
   Some browsers already do this for <video controls> and some do not, so the click only acts
   when the browser left the state unchanged. Clicks on the control bar, and taps on touch screens, are left alone. */
(function () {
  "use strict";
  var CONTROLS = 56; // px at the bottom where the browser draws its controls
  document.querySelectorAll("video[controls]").forEach(function (video) {
    var wasPaused = null;
    function onPicture(e) {
      var r = video.getBoundingClientRect();
      return e.clientY < r.bottom - CONTROLS;
    }
    video.addEventListener("pointerdown", function (e) {
      // touch taps stay with the browser: they show the controls or seek, and must not pause
      wasPaused = (e.pointerType === "mouse" && e.button === 0 && onPicture(e)) ? video.paused : null;
    });
    video.addEventListener("click", function (e) {
      if (wasPaused === null || !onPicture(e)) return;
      var before = wasPaused;
      wasPaused = null;
      setTimeout(function () {
        if (video.paused !== before) return; // the browser already toggled it
        if (video.paused) video.play().catch(function () {}); else video.pause();
      }, 0);
    });
  });
})();
