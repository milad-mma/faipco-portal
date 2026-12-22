import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { runInNewContext } from "node:vm";
import { androidUpdateMode } from "../src/utils/androidRelease.js";

test("installed version, publication and required threshold are checked independently", () => {
  assert.equal(androidUpdateMode(null, 8, 8), null);
  assert.equal(androidUpdateMode(8, 8, 8), null);
  assert.equal(androidUpdateMode(9, 8, 8), null);
  assert.equal(androidUpdateMode(7, 8, 7), "optional");
  assert.equal(androidUpdateMode(7, 8, 8), "required");
  assert.equal(androidUpdateMode(7, 8, 9), "optional");
});

test("a late installation refreshes every open portal tab once, even after a later build", async () => {
  const code = readFileSync(new URL("../src/sw.js", import.meta.url), "utf8").replace(/^import .*;\s*$/gm, "");
  const delivered = [];
  const pages = ["first", "second", "editor"].map(id => ({
    frameType: "top-level", postMessage(message, ports) {
      delivered.push([id, message.stamp]);
      ports[0].postMessage("handled");
      ports[0].close();
    },
  }));
  let stored, skipped = 0;
  const cache = { match: async () => stored && new Response(stored), put: async (_, r) => { stored = await r.text(); } };
  const stamp = "20200101000000000000";
  async function installBuild() {
    const handlers = {};
    runInNewContext(code, {
      __APP_BUILD__: "1797917103014", self: { FAIPCO_REFRESH_STAMP: stamp, __WB_MANIFEST: [], addEventListener(t, f) { handlers[t] = f; },
        skipWaiting() { skipped++; }, clients: { claim() {}, matchAll: () => pages } },
      caches: { open: async () => cache }, Response, MessageChannel, setTimeout, clearTimeout,
      precacheAndRoute() {}, createHandlerBoundToURL() {}, registerRoute() {}, NavigationRoute: class {}, NetworkOnly: class {},
    });
    for (const name of ["install", "activate"]) {
      let completion;
      handlers[name]({ waitUntil(p) { completion = p; } });
      await completion;
    }
  }
  await installBuild();
  await installBuild();
  assert.equal(skipped, 2);
  assert.deepEqual(delivered, [stamp, "00000001797917103014"].flatMap(id =>
    [["first", id], ["second", id], ["editor", id]]));
});
