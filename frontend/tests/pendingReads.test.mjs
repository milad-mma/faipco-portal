import test from "node:test";
import assert from "node:assert/strict";
import { createPendingReads } from "../src/api/pendingReads.js";

test("concurrent reads share only the same session and query, never a completed response", async () => {
  const reads = createPendingReads();
  let calls = 0;
  const read = async () => ++calls;
  const get = (user, page) => reads.run(user, "/sites?page=" + page, read);
  assert.deepEqual(await Promise.all([get("a", 1), get("a", 1), get("a", 2), get("b", 1)]), [1, 1, 2, 3]);
  assert.equal(await get("a", 1), 4);
});

test("a write invalidates old reads and a rejected read permits retry", async () => {
  const reads = createPendingReads();
  const old = reads.run("a", "/sites", async () => 1);
  reads.clear();
  let finish;
  const next = reads.run("a", "/sites", () => new Promise(resolve => { finish = resolve; }));
  await assert.rejects(old, { code: "ERR_CANCELED" });
  assert.equal(reads.run("a", "/sites", async () => 3), next);
  finish(2);
  assert.equal(await next, 2);
  await assert.rejects(reads.run("a", "/sites", async () => { throw Error("failed"); }));
  assert.equal(await reads.run("a", "/sites", async () => 4), 4);
});
