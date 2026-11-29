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

test("one reload per stamp and an edited page waits for the user", () => {
  const document = new EventTarget(), worker = new EventTarget(), stored = new Map();
  document.querySelector = () => null;
  let reloads = 0, deferred = 0;
  const ctx = { document, navigator: { serviceWorker: worker },
    localStorage: { getItem: k => stored.get(k), setItem: (k,v) => stored.set(k,v) },
    window: { location: { reload: () => reloads++ } } };
  const code = readFileSync(new URL("../src/utils/forcedRefresh.js", import.meta.url), "utf8");
  const listen = runInNewContext(code.replace("export function", "function") + "\nlistenForForcedRefresh", ctx);
  const send = stamp => worker.dispatchEvent(Object.assign(new Event("message"),
    {data: {type: "FAIPCO_FORCE_REFRESH", stamp}}));
  let stop = listen(() => deferred++);
  send("20261129000000000001");
  stop();
  stop = listen(() => deferred++);
  send("20261129000000000001");
  document.dispatchEvent(new Event("input"));
  send("20261129000000000002");
  assert.equal(reloads, 1);
  assert.equal(deferred, 1);
  stop();
});
