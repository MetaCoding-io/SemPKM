/**
 * Active-tab favicon swap.
 *
 * Browsers have no "selected tab" favicon state, but the active tab's document
 * is the only one with visibilityState === 'visible'. Swap the SVG icon to the
 * ink variant while visible (readable on orange selected tabs) and back to the
 * orange gradient variant when the tab goes to the background.
 *
 * Only the SVG <link> is swapped; browsers that ignore SVG favicons (older
 * Safari) keep the PNG fallback unchanged.
 */
(function () {
  var link = document.querySelector('link[rel="icon"][type="image/svg+xml"]');
  if (!link) return;
  var IDLE = '/favicon.svg';
  var ACTIVE = '/favicon-active.svg';
  function sync() {
    var want = document.visibilityState === 'visible' ? ACTIVE : IDLE;
    if (link.getAttribute('href') !== want) link.setAttribute('href', want);
  }
  document.addEventListener('visibilitychange', sync);
  sync();
})();
