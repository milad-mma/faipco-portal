// The report API sets contains_profanity only when disclosure is enabled.
// Without an explicit decision, keep anonymous messages masked.
export function maskFeedbackSender(message) {
  return message.is_anonymous_requested !== false && message.contains_profanity !== true;
}
