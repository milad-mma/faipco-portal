// The worker addresses one top-level client per activation. Track edits in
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
      if (localStorage.getItem("faipco-last-forced-refresh") === stamp) return;
      localStorage.setItem("faipco-last-forced-refresh", stamp);
    } catch { /* The worker still dispatches once per activation. */ }
    const editor = document.querySelector('[contenteditable="true"], [role="dialog"], input[type="file"]');
    if (edited || editor || document.querySelector("form")) onDeferred();
    else window.location.reload();
  }
  navigator.serviceWorker?.addEventListener("message", receive);
  return () => {
    events.forEach(name => document.removeEventListener(name, markEdited, true));
    navigator.serviceWorker?.removeEventListener("message", receive);
  };
}
