/**
 * EifelRP Career Edition - VR view of the phone (experimental, not part of upstream EifelRP).
 *
 * Only active with ?vr=<screen>, which is how vr.html opens the page. Does nothing otherwise.
 * - muted: announcements, camera sounds and radio already come from the normal phone window
 * - opens the requested screen right away
 * - draws the map at a higher resolution (?dpr=)
 * Must be loaded before phone.js.
 */
(() => {
  "use strict";
  const params = new URLSearchParams(window.location.search);
  const screenName = params.get("vr");
  if (!screenName) return;

  const dpr = Math.max(1, Math.min(4, Number(params.get("dpr")) || 1));
  const replace = (name, value) =>
    Object.defineProperty(window, name, { configurable: true, get: () => value });
  replace("devicePixelRatio", dpr);
  replace("AudioContext", undefined);
  replace("webkitAudioContext", undefined);
  replace("speechSynthesis", undefined);
  HTMLMediaElement.prototype.play = () => Promise.reject(new DOMException("VR view is muted", "NotAllowedError"));

  // load fires only after phone.js (type=module) has finished.
  window.addEventListener("load", () => {
    document.querySelector(`[data-open="${CSS.escape(screenName)}"]`)?.click();
  });
})();
