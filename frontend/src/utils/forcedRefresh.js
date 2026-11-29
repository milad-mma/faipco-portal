// The worker addresses all top-level clients per activation. Track edits in
// memory so unsaved payroll, personnel and letter content never enters storage.
export function listenForForcedRefresh(onDeferred) {
  let edited = false;
  let lastStamp = null;
  const markEdited = () => { edited = true; };
  const events = ["input", "change", "compositionstart", "drop"];
  events.forEach(name => document.addEventListener(name, markEdited, true));
  function receive(event) {
    const { type, stamp } = event.data || {};
    if (type !== "FAIPCO_FORCE_REFRESH" || !/^\d{20}$/.test(stamp)) return;
    event.ports?.[0]?.postMessage("handled");
    if (stamp === lastStamp) return;
    lastStamp = stamp;
    try {
      if (sessionStorage.getItem("faipco-last-forced-refresh") === stamp) return;
    } catch { /* The worker still dispatches once per activation. */ }
    const editor = document.querySelector('[contenteditable="true"], [role="dialog"], input[type="file"]');
    const reload = () => {
      try { sessionStorage.setItem("faipco-last-forced-refresh", stamp); } catch { /* private mode */ }
      window.location.reload();
    };
    if (edited || editor) onDeferred(reload);
    else reload();
  }
  navigator.serviceWorker?.addEventListener("message", receive);
  // A tab restored from the back/forward cache may have missed activation.
  const checkDocument = () => {
    if (typeof __APP_BUILD__ !== "undefined") {
      navigator.serviceWorker?.controller?.postMessage({ type: "FAIPCO_CHECK_DOCUMENT", build: __APP_BUILD__ });
    }
  };
  checkDocument();
  window.addEventListener("pageshow", checkDocument);
  return () => {
    window.removeEventListener("pageshow", checkDocument);
    events.forEach(name => document.removeEventListener(name, markEdited, true));
    navigator.serviceWorker?.removeEventListener("message", receive);
  };
}
