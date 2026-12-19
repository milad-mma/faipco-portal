/*
 * Service Worker پرتال FAIPCO؛ با vite-plugin-pwa (استراتژی injectManifest) ساخته می‌شود.
 *
 * وظایف:
 *   ۱. Precache دارایی‌های اصلی برنامه (App Shell: JS/CSS/HTML خروجی Vite)
 *      تا با قطعی لحظه‌ای اینترنت، بارگذاری مجدد صفحه با ChunkLoadError/صفحه‌ی سفید مواجه نشود.
 *   ۲. Fallback ناوبری به index.html (برنامه SPA است و مسیرهایی مثل /notices روی سرور وجود ندارند).
 *   ۳. دریافت و نمایش پیام‌های Push از سرور و باز کردن مقصد با کلیک روی اعلان.
 *   ۴. به‌روزرسانی کنترل‌شده: نسخه‌ی جدید تا تأیید کاربر (پیام SKIP_WAITING) در حالت waiting می‌ماند.
 *
 * برنامه Offline-first نیست: فقط پوسته‌ی برنامه Precache می‌شود و داده‌های API همیشه از شبکه خوانده می‌شوند.
 */
import { precacheAndRoute, createHandlerBoundToURL } from "workbox-precaching";
import { registerRoute, NavigationRoute } from "workbox-routing";
import { NetworkOnly } from "workbox-strategies";

// Precache پوسته‌ی برنامه: vite-plugin-pwa هنگام Build به‌جای self.__WB_MANIFEST فهرست فایل‌های خروجی
// (با Hash نسخه) را قرار می‌دهد؛ با هر Build نام فایل‌ها عوض می‌شود و فایل‌های قدیمی از کش خارج می‌شوند
precacheAndRoute(self.__WB_MANIFEST);

// درخواست‌های API (/api/) با NetworkOnly همیشه مستقیم از سرور پاسخ داده می‌شوند و هرگز از Cache نمی‌آیند
// تا داده‌ی قدیمی (مثل لیست اطلاعیه‌ها یا وضعیت پرسنل) نمایش داده نشود
registerRoute(({ url }) => url.pathname.startsWith("/api/"), new NetworkOnly());

// درخواست‌های ناوبری (باز کردن مستقیم یا Refresh یک مسیر مثل /notices) با index.html پیش‌کش‌شده پاسخ داده می‌شوند
const navigationHandler = createHandlerBoundToURL("/index.html");
// فایل‌های واقعی (assetlinks) نباید با index.html جواب داده شوند
// Recovery path for clients upgrading FROM the old release: it deleted every
// Cache Storage entry before sending SKIP_WAITING. If the new worker's precache
// was also erased, fetch the shell from the network instead of showing a blank
// page. Normal updates still use the precached shell.
registerRoute(new NavigationRoute(async (context) => {
  try {
    return await navigationHandler(context);
  } catch {
    return fetch("/index.html", { cache: "no-store" });
  }
}, { denylist: [/^\/\.well-known\//] }));

// آیکون‌های اعلان: Chrome تصویر icon/badge را هنگام نمایش اعلان از شبکه می‌گیرد؛ اگر گوشی در آن لحظه در خواب
// (Doze) باشد یا اینترنتش ضعیف، گرفتن تصویر شکست می‌خورد و Chrome زنگوله‌ی پیش‌فرض خودش را نشان می‌دهد («گاهی با
// لوگو، گاهی زنگوله»). برای همین هر دو تصویر در Cache نگه داشته و به‌صورت data: URL به اعلان داده می‌شوند.
const NOTIFICATION_ICON_CACHE = "faipco-notification-icons-v1";
const NOTIFICATION_ICON = "/icons/icon-192.png";
const NOTIFICATION_BADGE = "/icons/badge-96.png";

async function cacheNotificationIcons() {
  try {
    const cache = await caches.open(NOTIFICATION_ICON_CACHE);
    await cache.addAll([NOTIFICATION_ICON, NOTIFICATION_BADGE]);
  } catch {
    // بدون اینترنت هنگام نصب: در اولین Push دوباره تلاش می‌شود
  }
}

// تصویر را از Cache (یا در نبودش از شبکه و ذخیره در Cache) به data: URL تبدیل می‌کند؛ شکست ← همان آدرس معمولی
async function notificationImage(path) {
  try {
    const cache = await caches.open(NOTIFICATION_ICON_CACHE);
    let response = await cache.match(path);
    if (!response) {
      response = await fetch(path);
      if (response.ok) await cache.put(path, response.clone());
    }
    const type = response?.headers.get("content-type") || "";
    // نبود فایل آیکون ← index.html با کد 200 (fallback صفحه‌ها)؛ نباید به‌جای تصویر استفاده شود
    if (!response || !response.ok || !type.startsWith("image/")) return path;
    const bytes = new Uint8Array(await response.arrayBuffer());
    let binary = "";
    for (let i = 0; i < bytes.length; i += 0x8000) binary += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
    return `data:${type};base64,${btoa(binary)}`;
  } catch {
    return path;
  }
}

// Device-local Push gate and per-event deduplication survive browser restarts.
// The endpoint is also restricted server-side to an unrevoked user_session.
function pushSecurityDb() {
  return new Promise((resolve, reject) => {
    const request = indexedDB.open("faipco-push-security-v1", 1);
    request.onupgradeneeded = () => {
      const db = request.result;
      if (!db.objectStoreNames.contains("meta")) db.createObjectStore("meta");
      if (!db.objectStoreNames.contains("seen")) db.createObjectStore("seen");
    };
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error);
  });
}

async function activePushSessionMarker() {
  try {
    const db = await pushSecurityDb();
    try {
      return await new Promise((resolve, reject) => {
        const tx = db.transaction("meta", "readonly");
        const store = tx.objectStore("meta");
        const enabled = store.get("enabled");
        const marker = store.get("sessionMarker");
        tx.oncomplete = () => resolve(enabled.result === true ? marker.result : null);
        tx.onerror = () => reject(tx.error);
        tx.onabort = () => reject(tx.error);
      });
    } finally { db.close(); }
  } catch { return null; } // fail closed: never show an unverified Push
}

async function storePushEnabled(enabled, sessionMarker = null) {
  const db = await pushSecurityDb();
  try {
    await new Promise((resolve, reject) => {
      const tx = db.transaction("meta", "readwrite");
      const store = tx.objectStore("meta");
      store.put(Boolean(enabled), "enabled");
      store.put(enabled ? sessionMarker : null, "sessionMarker");
      tx.oncomplete = resolve;
      tx.onerror = () => reject(tx.error);
      tx.onabort = () => reject(tx.error);
    });
  } finally { db.close(); }
}

async function claimOaNotification(key) {
  // Atomic read/write: two concurrent Push deliveries for the same event can
  // only show one notification, even if the original was already dismissed.
  const db = await pushSecurityDb();
  try {
    return await new Promise((resolve, reject) => {
      const tx = db.transaction("seen", "readwrite");
      const seen = tx.objectStore("seen");
      const request = seen.get(key);
      let accepted = false;
      request.onsuccess = () => {
        if (!request.result) {
          accepted = true;
          seen.put(Date.now(), key);
        }
      };
      tx.oncomplete = () => resolve(accepted);
      tx.onerror = () => reject(tx.error);
      tx.onabort = () => reject(tx.error);
    });
  } finally { db.close(); }
}

// Only the handler that acquired a claim calls this, and only if it did not
// display a notification. A later delivery of the same OA event may try again.
async function releaseOaNotification(key) {
  const db = await pushSecurityDb();
  try {
    await new Promise((resolve, reject) => {
      const tx = db.transaction("seen", "readwrite");
      tx.objectStore("seen").delete(key);
      tx.oncomplete = resolve;
      tx.onerror = () => reject(tx.error);
      tx.onabort = () => reject(tx.error);
    });
  } finally { db.close(); }
}

// Receipt failures must not delay opening the target or prevent notification display.
async function receiptStore(mode, operation) {
  const db = await new Promise((resolve, reject) => {
    const req = indexedDB.open("faipco-notification-receipts", 1);
    req.onupgradeneeded = () => req.result.createObjectStore("pending", { keyPath: "id" });
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error);
  });
  try {
    return await new Promise((resolve, reject) => {
      const tx = db.transaction("pending", mode);
      const req = operation(tx.objectStore("pending"));
      tx.oncomplete = () => resolve(req.result);
      tx.onabort = tx.onerror = () => reject(tx.error);
    });
  } finally { db.close(); }
}

async function postReceipt({ token, action }) {
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 6000);
  try {
    const response = await fetch("/api/v1/push/receipt", {
      method: "POST", headers: { "Content-Type": "application/json" },
      credentials: "omit", cache: "no-store", signal: controller.signal,
      body: JSON.stringify({ token, action }),
    });
    return response.status === 204 || response.status === 400;
  } finally { clearTimeout(timeout); }
}

let flushingReceipts;
function flushReceipts() {
  if (!flushingReceipts) flushingReceipts = (async () => {
    const pending = await receiptStore("readonly", store => store.getAll());
    for (let start = 0; start < pending.length; start += 8) {
      await Promise.all(pending.slice(start, start + 8).map(async item => {
        if (!(await postReceipt(item))) throw new Error("receipt pending");
        await receiptStore("readwrite", store => store.delete(item.id));
      }));
    }
  })().finally(() => { flushingReceipts = null; });
  return flushingReceipts;
}

async function reportReceipt(token, action) {
  if (!token) return;
  const item = { id: token + ":" + action, token, action };
  try {
    await receiptStore("readwrite", store => store.put(item));
  } catch {
    await postReceipt(item).catch(() => {});
    return;
  }
  try {
    if (await postReceipt(item)) {
      await receiptStore("readwrite", store => store.delete(item.id));
    }
    await flushReceipts();
  } catch {
    try { await self.registration.sync?.register("faipco-receipts"); } catch { /* retry on next visit */ }
  }
}

self.addEventListener("sync", event => {
  if (event.tag === "faipco-receipts") event.waitUntil(flushReceipts());
});

// رویداد نصب نسخه‌ی جدید Service Worker
self.addEventListener("install", (event) => {
  // دانلود آیکون‌های اختیاری نباید نصب SW و آپدیت TWA را روی اینترنت کند معطل کند.
  // اگر بارگیری بیش از ۱.۵ ثانیه طول کشید، نصب ادامه می‌یابد؛ خود Push بعداً تصاویر را دریافت می‌کند.
  event.waitUntil(Promise.race([
    cacheNotificationIcons(),
    new Promise((resolve) => setTimeout(resolve, 1500)),
  ]));
  // skipWaiting خودکار صدا زده نمی‌شود: نسخه‌ی جدید در حالت waiting می‌ماند تا کاربر با دکمه‌ی «بارگذاری»
  // تأیید کند، تا Reload ناخواسته وسط پر کردن یک فرم (مثل نوشتن اطلاعیه) رخ ندهد
});

// دریافت پیام SKIP_WAITING از utils/serviceWorker.js (وقتی کاربر دکمه‌ی «بارگذاری نسخه جدید» را می‌زند)
// و فعال کردن فوری نسخه‌ی در انتظار
self.addEventListener("message", (event) => {
  if (event.data?.type === "FAIPCO_LOCAL_PUSH") {
    const payload = event.data.payload;
    if (event.source?.type === "window" && new URL(event.source.url).origin === self.location.origin &&
        payload?.notification_key && payload.receipt_token && !payload.android_fallback) {
      event.waitUntil(displayPortalNotification(payload));
    }
    return;
  }
  if (event.data?.type === "FAIPCO_CHECK_DOCUMENT" && self.FAIPCO_REFRESH_STAMP &&
      event.data.build !== __APP_BUILD__ && event.source?.type === "window") {
    event.source.postMessage({ type: "FAIPCO_FORCE_REFRESH", stamp: self.FAIPCO_REFRESH_STAMP });
  }
  if (event.data?.type === "FLUSH_PUSH_RECEIPTS") event.waitUntil(flushReceipts().catch(() => {}));
  if (event.data?.type === "SKIP_WAITING") {
    self.skipWaiting();
  }
  if (event.data?.type === "FAIPCO_PUSH_SESSION") {
    event.waitUntil((async () => {
      await storePushEnabled(event.data.enabled, event.data.sessionMarker);
      if (!event.data.enabled) {
        const shown = await self.registration.getNotifications();
        shown.forEach((notice) => notice.close());
      }
    })().catch(() => {}));
  }
});

// پس از فعال شدن، کنترل همه‌ی تب‌های باز فوراً به همین نسخه سپرده می‌شود
// The server appends the latest admin stamp to the published worker. Remember
// completed activations across launches so ordinary future builds stay manual.
const refreshState = "faipco-forced-refresh-v1";
const refreshKey = "/__faipco_applied_refresh";
async function pendingRefresh() {
  const stamp = self.FAIPCO_REFRESH_STAMP;
  if (!stamp) return false;
  const cache = await caches.open(refreshState);
  const previous = await cache.match(refreshKey);
  return !previous || await previous.text() !== stamp;
}

self.addEventListener("install", event => {
  if (self.FAIPCO_REFRESH_STAMP) event.waitUntil((async () => {
    if (await pendingRefresh()) await self.skipWaiting();
  })());
});

async function refreshPage(page, stamp) {
  const channel = new MessageChannel();
  const handled = await new Promise(resolve => {
    const timeout = setTimeout(() => resolve(false), 2500);
    channel.port1.onmessage = () => { clearTimeout(timeout); resolve(true); };
    page.postMessage({ type: "FAIPCO_FORCE_REFRESH", stamp }, [channel.port2]);
  });
  channel.port1.close();
  if (!handled && new URL(page.url).pathname === "/my-dashboard") {
    // Old shells without the edit-aware listener can safely refresh the dashboard.
    const current = await self.clients.get(page.id);
    if (current?.url === page.url) await current.navigate(current.url);
  }
}

self.addEventListener("activate", event => {
  event.waitUntil((async () => {
    await self.clients.claim();
    if (!await pendingRefresh()) return;
    const pages = await self.clients.matchAll({ type: "window" });
    await Promise.allSettled(pages.filter(page => page.frameType !== "nested")
      .map(page => refreshPage(page, self.FAIPCO_REFRESH_STAMP)));
    const cache = await caches.open(refreshState);
    await cache.put(refreshKey, new Response(self.FAIPCO_REFRESH_STAMP));
  })());
});

// دریافت پیام Push از سرور و نمایش آن به صورت Notification سیستمی؛ برای هر اولویتی با صدا و ویبره نمایش داده می‌شود.
// سپس به تب‌های باز برنامه پیام می‌دهد تا لیست اطلاعیه‌ها را بدون Reload تازه کنند.
// عنوان پیش‌فرض کلی و بدون نام شرکت است چون Service Worker به BrandingContext دسترسی ندارد؛
// فقط وقتی استفاده می‌شود که Payload سرور عنوانی نداشته باشد.
self.addEventListener("push", (event) => {
  let payload = { title: "اطلاعیه جدید", body: "یک اطلاعیه جدید دریافت شد", url: "/notices", priority: "normal" };
  try {
    if (event.data) {
      payload = { ...payload, ...event.data.json() };
    }
  } catch (e) {
    // اگر بدنه پیام JSON نبود، از مقادیر پیش‌فرض بالا استفاده می‌شود
  }

  event.waitUntil(displayPortalNotification(payload));
});

// Both entry points must acquire the very same IndexedDB claim.
async function displayPortalNotification(payload) {
  const marker = await activePushSessionMarker();
  if (!marker || !payload.session_marker || marker !== payload.session_marker) return;
  const eventKey = typeof payload.notification_key === "string" ? payload.notification_key : null;
  const oaKey = eventKey?.startsWith("dispatch:") ? JSON.stringify([marker, eventKey]) : eventKey;
  let iconTimer;
  const [icon, badge] = await Promise.race([
    Promise.all([notificationImage(NOTIFICATION_ICON), notificationImage(NOTIFICATION_BADGE)]),
    new Promise(resolve => { iconTimer = setTimeout(() => resolve([NOTIFICATION_ICON, NOTIFICATION_BADGE]), 1500); }),
  ]).finally(() => clearTimeout(iconTimer));
  // Images can involve network I/O. Recheck the active session before
  // claiming or showing anything after that asynchronous gap.
  if (await activePushSessionMarker() !== marker) return;
  if (payload.android_fallback) {
    const response = await fetch("/api/v1/push/fallback-display", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ token: payload.receipt_token, action: "received" }),
    });
    if (!response.ok || !(await response.json()).display) return;
  }
  if (oaKey) {
    // A storage failure must not display possibly duplicated OA notifications.
    try { if (!(await claimOaNotification(oaKey))) return; } catch { return; }
  }
  const tag = oaKey ? `faipco-event-${oaKey}` : `faipco-notice-${Date.now()}`;
  let displayed = false;
  try {
    // An IndexedDB claim is asynchronous too; the account may have changed.
    if (oaKey && await activePushSessionMarker() !== marker) return;
    await self.registration.showNotification(payload.title, {
      body: payload.body,
      // icon: تصویر رنگی بزرگ لوگو — داخل بدنه اعلان (وقتی باز می‌شود) دیده می‌شود
      icon,
      // badge: نسخه‌ی تک‌رنگ (سفید روی شفاف) لوگو برای نوار وضعیت اندروید؛
      // اندروید badge را همیشه تک‌رنگ (Silhouette) رندر می‌کند و آیکون رنگی به لکه‌ای نامفهوم تبدیل می‌شود
      badge,
      dir: "rtl", // جهت متن اعلان راست‌به‌چپ
      lang: "fa", // زبان متن اعلان
      data: { androidFallback: !!payload.android_fallback, url: payload.url || "/notices", sessionMarker: marker, receiptToken: payload.receipt_token }, // مسیر مقصد برای استفاده در رویداد notificationclick
      requireInteraction: true, // اعلان خودش بسته نمی‌شود، تا کاربر حتماً ببیندش
      silent: false, // صدای پیش‌فرض اعلان سیستم پخش شود (هیچ‌وقت بی‌صدا نباشد)
      vibrate: [400, 150, 400, 150, 400], // الگوی ویبره قوی و واضح، برای هر اولویتی یکسان
      tag,
      renotify: false,
    });
    displayed = true;
  } finally {
    // Do not consume an OA event when no notification was displayed.
    // Preserve successful claims even if refreshing open clients fails.
    if (oaKey && !displayed) {
      try { await releaseOaNotification(oaKey); } catch { /* fail closed */ }
    }
  }
  // Logout can overlap the OS display call. Close this session's newly
  // displayed notification (not a new account's) and do not refresh tabs.
  // A notification already presented by the OS cannot be recalled atomically.
  if (await activePushSessionMarker() !== marker) {
    try {
      const shown = await self.registration.getNotifications({ tag });
      shown.filter(notice => notice.data?.sessionMarker === marker)
        .forEach(notice => notice.close());
    } catch { /* best effort */ }
    return;
  }

  // ارسال پیام faipco-notice-push به همه‌ی تب‌های باز برنامه تا لیست اطلاعیه‌ها را بدون Reload دوباره بخوانند
  const { receipt_token, ...clientPayload } = payload;
  const receipt = reportReceipt(receipt_token, "received");
  const clientsList = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
  clientsList.forEach((client) => client.postMessage({ type: "faipco-notice-push", ...clientPayload }));
  await receipt;
}

// کلیک روی Notification: اعلان بسته می‌شود؛ اولین تب باز برنامه به مسیر مقصد می‌رود و فوکوس می‌گیرد، وگرنه تب جدید باز می‌شود
self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const targetUrl = event.notification.data?.url || "/notices";

  event.waitUntil(Promise.all([
    (async () => {
      const data = event.notification.data;
      if (data?.receiptToken && await activePushSessionMarker() === data.sessionMarker) {
        await reportReceipt(data.receiptToken, "opened");
      }
    })().catch(() => {}),
    (async () => {
      const data = event.notification.data;
      if (!data?.sessionMarker || await activePushSessionMarker() !== data.sessionMarker) return;
      const url = new URL(targetUrl, self.location.origin);
      if (url.origin !== self.location.origin || url.username || url.password) return;
      // Do not force a regular Samsung browser tab to the front for an app fallback.
      // Let the browser resolve the same-origin HTTPS launch. Native clicks use PendingIntent.
      if (data.androidFallback) return self.clients.openWindow(url.href);
      const clientsList = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
      for (const client of clientsList) {
        if (new URL(client.url).origin === self.location.origin && "focus" in client) {
          try {
            const next = await client.navigate(url.href);
            return await (next || client).focus();
          } catch { /* try another open client */ }
        }
      }
      return self.clients.openWindow(url.href);
    })()
  ]));
});
