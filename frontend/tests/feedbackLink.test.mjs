import test from "node:test";
import assert from "node:assert/strict";
import { feedbackLoginPath, feedbackAfterLogin } from "../src/utils/feedbackLink.js";

test("feedback notification login preserves exact conversation and reply", () => {
  for (const path of ["/feedback?tab=assigned&id=25&reply=52","/feedback-report?id=25", "/feedback-report?id=25&reply=51", "/feedback?tab=mine&id=25&reply=52"]) {
    const link = new URL(path + "&source=android-app", "https://portal.invalid");
    const login = feedbackLoginPath(link.pathname, link.search);
    assert.equal(feedbackAfterLogin(new URL(login, link).searchParams), path);
  }
});

test("reject unrelated destinations, old links and invalid ids", () => {
  for (const id of ["", "0", "xyz", "2147483648", "1/2"]) {
    assert.equal(feedbackLoginPath("/feedback-report", "?id=" + id), null);
  }
  assert.equal(feedbackLoginPath("/feedback", "?tab=mine"), null);
  assert.equal(feedbackLoginPath("/notices", "?id=1"), null);
  assert.equal(feedbackAfterLogin(new URLSearchParams("feedback=other&id=3")), null);
});
