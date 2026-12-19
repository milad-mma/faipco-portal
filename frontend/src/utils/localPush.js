import { apiClient } from "../api/client";

// The socket carries a wake-up only. A live, authenticated browser must still
// own the endpoint. The worker checks the durable session again before display.
export function localPushReader() {
  let running = false;
  let again = false;
  let stopped = false;
  const controller = new AbortController();
  async function read() {
    if (stopped || !navigator.serviceWorker || window.Notification?.permission !== "granted") return;
    if (running) { again = true; return; }
    running = true;
    try {
      const registration = await navigator.serviceWorker.getRegistration();
      const subscription = await registration?.pushManager?.getSubscription();
      if (!subscription?.endpoint || !registration.active) return;
      let cursor = 0, office_cursor = 0;
      while (!stopped) {
        const { data } = await apiClient.post("/push/local-inbox",
          { endpoint: subscription.endpoint, cursor, office_cursor },
          { signal: controller.signal, timeout: 10000 });
        if (stopped || !Array.isArray(data?.items)) return;
        for (const payload of data.items) {
          registration.active?.postMessage({ type: "FAIPCO_LOCAL_PUSH", payload });
        }
        if (!data.more || (cursor === data.cursor && office_cursor === data.office_cursor)) break;
        cursor = data.cursor;
        office_cursor = data.office_cursor;
      }
    } catch { /* A closed tab or unavailable API leaves Web Push eligible. */ }
    finally {
      running = false;
      if (again && !stopped) { again = false; void read(); }
    }
  }
  return { read, stop() { stopped = true; controller.abort(); } };
}
