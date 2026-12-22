// No periodic version polling. Only a fully installed worker announces a build.
export const UPDATE_ACTIVITY_EVENT = "faipco-update-activity";
const updateActivityReasons = new Set();

/** Update activities include the admin's server deployment and a user's SW activation.
 * A separate event lets the offline banner distinguish planned deployment from loss of connectivity.
 */
export function setPortalUpdateActivity(reason, active) {
  if (active) updateActivityReasons.add(reason);
  else updateActivityReasons.delete(reason);
  window.dispatchEvent(new CustomEvent(UPDATE_ACTIVITY_EVENT, {
    detail: { active: updateActivityReasons.size > 0 },
  }));
}

export function isPortalUpdateActive() {
  return updateActivityReasons.size > 0;
}

const CURRENT_BUILD = String(__APP_BUILD__);
let registration;
let registering = false;
let checking = false;
let queued = false;
let lastStamp;

async function check() {
  if (!registration || navigator.onLine === false) return;
  if (checking) { queued = true; return; }
  checking = true;
  try {
    await registration.update();
  } catch {
    // The existing controller remains available until a later successful install.
  } finally {
    checking = false;
    if (queued) { queued = false; void check(); }
  }
}

export function onReleasePublished(build) {
  if (typeof build === "string" && /^[\w.-]{1,96}$/.test(build) && build !== CURRENT_BUILD) void check();
}

export function onCacheRefreshPublished(stamp) {
  if (typeof stamp !== "string" || !/^\d{14}(?:\d{6})?$/.test(stamp) || stamp === lastStamp) return;
  if (registration) { lastStamp = stamp; void check(); }
}

export function registerServiceWorker() {
  if (!("serviceWorker" in navigator)) return;
  const sw = navigator.serviceWorker;
  const flush = () => registration?.active?.postMessage({ type: "FLUSH_PUSH_RECEIPTS" });
  async function register() {
    if (registering || registration) return;
    registering = true;
    try {
      registration = await sw.register("/sw.js", { updateViaCache: "none" });
      flush();
      if (registration.active && !registration.installing) void check();
    } catch (error) {
      console.error("ثبت Service Worker ناموفق بود:", error);
    } finally { registering = false; }
  }
  function resume() {
    if (registration) void check();
    else void register();
  }
  window.addEventListener("online", () => { flush(); resume(); });
  window.addEventListener("focus", resume);
  window.addEventListener("pageshow", e => { if (e.persisted) resume(); });
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible") resume();
  });
  sw.addEventListener("controllerchange", flush);
  void register();
}
