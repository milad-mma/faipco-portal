import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { runInNewContext } from "node:vm";

function tab({ live = "new", online = true, seen = new Map() } = {}) {
  const document = new EventTarget(), sw = new EventTarget(), window = new EventTarget();
  let reloads = 0, checks = 0, dialog = false, file = false, builds = 0;
  document.querySelector = () => dialog;
  document.querySelectorAll = () => file ? [{ files: [1] }] : [];
  sw.controller = { postMessage() { checks++; } };
  window.location = { pathname: "/login", reload() { reloads++; } };
  const navigator = { serviceWorker: sw, onLine: online };
  const code = readFileSync(new URL("../src/utils/forcedRefresh.js", import.meta.url), "utf8");
  const ctx = { __APP_BUILD__: "old", document, window, navigator, setTimeout, clearTimeout, AbortController,
    sessionStorage: { getItem: k => seen.get(k), setItem: (k,v) => seen.set(k,v) },
    fetch: async url => { builds++; return { ok: url === "/version.json", json: async () => ({ build: live }) }; } };
  const api = runInNewContext(code.replaceAll("export function", "function") +
    "\n;({stop: listenForForcedRefresh(), beginPortalWrite})", ctx);
  return { ...api, document, window, navigator, sw,
    get reloads() { return reloads; }, get checks() { return checks; }, get builds() { return builds; },
    dialog(v) { dialog = v; }, file(v) { file = v; },
    send(build = "new", forced = false, stamp = "20261222000000000001") {
      sw.dispatchEvent(Object.assign(new Event("message"), {
        source: sw.controller, data: {type:"FAIPCO_FORCE_REFRESH",build,forced,stamp}
      }));
    },
  };
}
const flush = () => new Promise(resolve => setTimeout(resolve, 10));

test("clean tabs refresh independently without consent, once per transition", async () => {
  const seen = new Map(), a = tab({seen}), b = tab();
  a.send(); a.send(); b.send(); await flush();
  assert.equal(a.reloads,1); assert.equal(b.reloads,1);
  const retry = tab({seen}); retry.send(); await flush(); assert.equal(retry.reloads,0);
});
test("same build, invalid stamp and stale controller do not cause reload loops", async () => {
  const t = tab({live:"old"});
  t.send("old"); t.send("new",false,"x"); assert.equal(t.builds,0);
  t.send(); await flush(); assert.equal(t.reloads,0);
});
test("forced same-build refresh works without prompts", () => {
  const t=tab(); t.send("old",true);t.send("old",true);assert.equal(t.reloads,1);
});
test("editing during build verification defers until leaving that form", async () => {
  const t=tab(); t.send(); t.document.dispatchEvent(new Event("input"));await flush();
  assert.equal(t.reloads,0);
  t.window.location.pathname="/my-dashboard";t.window.dispatchEvent(new Event("faipco-route-ready"));
  await flush();assert.equal(t.reloads,1);
});
test("pending writes and uploads finish before reload", async () => {
  const t=tab(), a=t.beginPortalWrite(), b=t.beginPortalWrite();t.send();
  a();await flush();assert.equal(t.reloads,0);b();await flush();assert.equal(t.reloads,1);
});
test("selected files and dialogs block a hidden tab reload", async () => {
  const t=tab(); t.file(true);t.send();await flush();assert.equal(t.reloads,0);
  t.file(false); t.dialog(true);t.window.dispatchEvent(new Event("pageshow"));await flush();
  assert.equal(t.reloads,0);
  t.dialog(false); t.document.dispatchEvent(new Event("visibilitychange"));await flush();assert.equal(t.reloads,1);
});
test("offline and suspended pages check on resume, without timers", async () => {
  const t=tab({online:false});t.send();await flush();assert.equal(t.reloads,0);
  t.navigator.onLine=true;t.window.dispatchEvent(new Event("online"));await flush();assert.equal(t.reloads,1);
  const count=t.checks;t.stop();t.window.dispatchEvent(new Event("pageshow"));assert.equal(t.checks,count);
});

test("no automatic update prompt or update copy in the portal shell, outage or chunk recovery", () => {
  for (const file of ["main.jsx", "components/Layout.jsx", "components/OfflineBanner.jsx", "components/AppErrorBoundary.jsx"]) {
    const source = readFileSync(new URL("../src/" + file, import.meta.url), "utf8")
      .replace(/\/\*[\s\S]*?\*\//g, "").replace(/\/\/.*$/gm,"");
    assert.doesNotMatch(source, /UpdatePrompt|نسخه.ی جدید پرتال|پرتال به.روز شده|سرور در حال به.روزرسانی|سامانه آماده به روزرسانی/);
  }
});

test("admin announcements remain independent from silent updates", () => {
  const read = path => readFileSync(new URL("../src/" + path, import.meta.url), "utf8");
  assert.match(read("components/Layout.jsx"), /<AnnouncementDialog \/>/);
  assert.match(read("pages/UpdatePage.jsx"), /<AnnouncementSettings \/>/);
  assert.match(read("components/AnnouncementDialog.jsx"), /if \(!data\?\.should_show\) return/);
  assert.doesNotMatch(read("utils/forcedRefresh.js"), /[Aa]nnouncement|UpdatePrompt/);
});
