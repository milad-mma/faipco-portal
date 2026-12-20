// A verified native launch is the only source of this transient proof. A normal
// browser, a stale tab flag or a remembered installation ID cannot initiate it.
const BLOCK = "faipco_android_signed_out";
export function blockRecovery() {
  try { localStorage.setItem(BLOCK, "1"); } catch { /* local credentials may already be gone */ }
}
export function allowRecovery() {
  try { localStorage.removeItem(BLOCK); } catch { /* fail closed */ }
}

export async function recoverMissingSession(request, stillCurrent) {
  function eligible() {
    return stillCurrent() && !localStorage.getItem(BLOCK) &&
      !localStorage.getItem("access_token") && !localStorage.getItem("refresh_token");
  }
  if (!request) return false;
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 5000);
  try {
    if (!eligible()) return false;
    // Same origin only. Avoid the normal 401/refresh interceptor and error logs.
    const response = await fetch("/api/v1/mobile/session/recover", {
      method: "POST", cache: "no-store", mode: "same-origin", redirect: "error",
      headers: { "Content-Type": "application/json" }, signal: controller.signal,
      body: JSON.stringify(request),
    });
    if (!response.ok) return false;
    const pair = await response.json();
    if (pair?.restored !== true || typeof pair.access_token !== "string" || !pair.access_token ||
        typeof pair.refresh_token !== "string" || !pair.refresh_token || !eligible()) return false;
    localStorage.setItem("refresh_token", pair.refresh_token);
    try { localStorage.setItem("access_token", pair.access_token); }
    catch {
      if (localStorage.getItem("refresh_token") === pair.refresh_token) localStorage.removeItem("refresh_token");
      return false;
    }
    return true;
  } catch { return false; }
  finally { clearTimeout(timer); }
}
