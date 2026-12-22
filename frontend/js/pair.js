/**
 * EifelRP Career Edition - takes the pairing token out of the address bar (not part of upstream EifelRP).
 * The server has already swapped it for a cookie with this very page load, so reloading still works
 * and the token stays out of screenshots, streams and the browser history.
 */
(() => {
  "use strict";
  const url = new URL(location.href);
  if (!url.searchParams.has("pair")) return;
  url.searchParams.delete("pair");
  history.replaceState(history.state, "", url.pathname + url.search + url.hash);
})();
