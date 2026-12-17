import test from "node:test";
import assert from "node:assert/strict";
import { maskFeedbackSender } from "../src/utils/feedbackIdentity.js";

test("flagged anonymous feedback is immediately visible when the API permits disclosure", () => {
  assert.equal(maskFeedbackSender({is_anonymous_requested:true, contains_profanity:true}), false);
});

test("ordinary anonymous messages and disabled disclosure keep click-to-reveal for admins", () => {
  for (const flag of [false, undefined, null, "false"]) {
    assert.equal(maskFeedbackSender({is_anonymous_requested:true, contains_profanity:flag, sender_name:"Test"}), true);
  }
});

test("non-anonymous feedback keeps the name visible", () => {
  assert.equal(maskFeedbackSender({is_anonymous_requested:false, contains_profanity:false}), false);
});
