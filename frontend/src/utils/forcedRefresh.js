// A release can be installed while an editor is open. Never serialize HR data.
let writes = 0;
let retry;
export function beginPortalWrite() {
  writes++;
  return () => {
    writes--;
    if (!writes && retry) setTimeout(retry, 0);
  };
}

export function listenForForcedRefresh() {
  const sw = navigator.serviceWorker;
  if (!sw) return () => {};
  const build = String(__APP_BUILD__);
  let pending = null;
  const edits = new Set();
  let observer;
  let verifying = false;
  let path = window.location.pathname;
  let reloading = false;
  const key = "faipco-last-forced-refresh";
  function markEdited(event) {
    if (event.target?.type !== "search") edits.add(event.target);
  }
  function blocked() {
    // Removed controls (e.g. a closed dialog) no longer hold up the whole tab.
    for (const el of edits) if (el?.isConnected === false) edits.delete(el);
    return writes || edits.size ||
      document.querySelector('[contenteditable="true"], [role="dialog"]') ||
      [...document.querySelectorAll('input[type="file"]')].some(el => el.files?.length);
  }
  async function attempt() {
    if (!pending || reloading || verifying || navigator.onLine === false) return;
    if (blocked()) {
      if (!observer && typeof MutationObserver !== "undefined") {
        observer = new MutationObserver(attempt);
        observer.observe(document.documentElement, { childList: true, subtree: true });
      }
      return;
    }
    observer?.disconnect();
    observer = null;
    const target = pending;
    // A cold online navigation can already have newer HTML than the controller.
    // Verify a mismatch against the live static file, never downgrade to a stale worker.
    if (!target.forced || target.build !== build) {
      verifying = true;
      const controller = new AbortController();
      const timer = setTimeout(() => controller.abort(), 5000);
      try {
        const response = await fetch("/version.json", { cache: "no-store", signal: controller.signal });
        if (!response.ok || (await response.json()).build !== target.build) return;
      } catch { return; }
      finally {
        clearTimeout(timer);
        verifying = false;
        if (target !== pending) void attempt();
      }
    }
    if (target !== pending || navigator.onLine === false) return;
    if (blocked()) { void attempt(); return; }
    const receipt = target.forced ? target.stamp : build + ":" + target.build;
    try {
      if (sessionStorage.getItem(key) === receipt) return;
      sessionStorage.setItem(key, receipt);
    } catch { /* A matching build suppresses another reload even without storage. */ }
    reloading = true;
    window.location.reload();
  }
  function receive(event) {
    const data = event.data || {};
    if (data.type !== "FAIPCO_FORCE_REFRESH" || !/^\d{20}$/.test(data.stamp)) return;
    event.ports?.[0]?.postMessage("handled");
    if (event.source && event.source !== sw.controller) return;
    if (!data.build || (data.build === build && !data.forced)) return;
    if (pending?.stamp !== data.stamp) pending = data;
    attempt();
  }
  function checkDocument() {
    sw.controller?.postMessage({ type: "FAIPCO_CHECK_DOCUMENT", build });
    attempt();
  }
  function routeChanged() {
    if (path === window.location.pathname) return;
    path = window.location.pathname;
    edits.clear();
    attempt();
  }
  const events = ["input", "change", "compositionstart", "drop"];
  events.forEach(name => document.addEventListener(name, markEdited, true));
  sw.addEventListener("message", receive);
  sw.addEventListener("controllerchange", checkDocument);
  window.addEventListener("pageshow", checkDocument);
  window.addEventListener("online", checkDocument);
  window.addEventListener("focus", checkDocument);
  window.addEventListener("faipco-route-ready", routeChanged);
  document.addEventListener("visibilitychange", checkDocument);
  retry = attempt;
  checkDocument();
  return () => {
    observer?.disconnect();
    retry = null;
    pending = null;
    events.forEach(name => document.removeEventListener(name, markEdited, true));
    sw.removeEventListener("message", receive);
    sw.removeEventListener("controllerchange", checkDocument);
    window.removeEventListener("pageshow", checkDocument);
    window.removeEventListener("online", checkDocument);
    window.removeEventListener("focus", checkDocument);
    window.removeEventListener("faipco-route-ready", routeChanged);
    document.removeEventListener("visibilitychange", checkDocument);
  };
}
