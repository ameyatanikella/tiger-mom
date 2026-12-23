// Instagram is a single-page app: clicking a reel changes the URL without a
// page load, so the network rule alone can't catch it. Watch the path instead.
(() => {
  const isReel = (p) => /^\/(reels?|[^/]+\/reels?)(\/|$)/.test(p);
  const blocked = chrome.runtime.getURL("blocked.html");
  const check = () => {
    if (isReel(location.pathname)) location.replace(blocked);
  };
  check();
  for (const fn of ["pushState", "replaceState"]) {
    const orig = history[fn];
    history[fn] = function (...args) {
      const r = orig.apply(this, args);
      check();
      return r;
    };
  }
  window.addEventListener("popstate", check);
  setInterval(check, 400);
  // On the home feed, stop any video that slips through from autoplaying.
  const pause = () => {
    if (location.pathname !== "/") return;
    document.querySelectorAll("video").forEach((v) => { if (!v.paused) v.pause(); });
  };
  new MutationObserver(pause).observe(document.documentElement, { childList: true, subtree: true });
})();
