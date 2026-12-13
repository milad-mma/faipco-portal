import test from "node:test";
import assert from "node:assert/strict";
import { answerErrors, numberText, digitHint } from "../src/pages/careers/answerErrors.js";

const code = { key: "code", type: "number", min_digits: 5, max_digits: 5, keep_leading_zeros: true };
const error = (value, f = code) => answerErrors([f], { code: value }, {}, "1")["1.code"];

test("career number preserves digit strings and counts zeros only when retained", () => {
  assert.equal(numberText(code, "۰۰١۲۳"), "00123");
  assert.equal(error("۰۰١۲۳"), undefined);
  assert.equal(error(""), undefined);
  assert.ok(error("0123"));
  assert.ok(error("001234"));
  assert.equal(digitHint(code), "دقیقاً ۵ رقم");
  assert.ok(error("00123", { ...code, keep_leading_zeros: false }));
  assert.equal(numberText({}, "000"), "000");
});

test("career number keeps decimal precision and checks value independently", () => {
  const f = { ...code, decimals: 2, min_digits: 3, keep_leading_zeros: false };
  assert.equal(numberText(f, "-۰۰۰٫۵۰"), "-0.50");
  assert.equal(numberText(f, "000"), "0");
  assert.equal(error("-۰۰۰٫۵۰", f), undefined);
  assert.ok(error("-۰۰۰٫۵۰", { ...f, minimum: 0 }));
  assert.ok(error("-1.2", f));
  assert.ok(error("0000000000000000001", f));
  assert.equal(numberText(code, "001234567890123456"), "001234567890123456");
});

test("career number limits work within repeating groups", () => {
  const group = { key: "jobs", type: "group", children: [code] };
  const messages = answerErrors([group], { jobs: [{ code: "00123" }, { code: "12" }] }, {}, "1");
  assert.deepEqual(Object.keys(messages), ["1.jobs.1.code"]);
});
