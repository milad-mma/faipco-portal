import test from "node:test";
import assert from "node:assert/strict";
import { releaseLines } from "../src/utils/androidRelease.js";

test("release notes preserve Enter and pasted lists without duplicating bullets", () => {
  assert.deepEqual(releaseLines(" - بهبود اعلان‌ها\r\n• ورود\n\nرفع اشکال\rAPK 1.0.12"), ["بهبود اعلان‌ها", "ورود", "رفع اشکال", "APK 1.0.12"]);
});
test("no heading for blank notes and no HTML parsing", () => {
  for (const value of [undefined, null, "", " \n  "]) assert.deepEqual(releaseLines(value), []);
  assert.deepEqual(releaseLines("<b>test</b>"), ["<b>test</b>"]);
});
