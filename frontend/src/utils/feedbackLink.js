// Rebuild only the two supported destinations. Never accept a redirect URL.
export function feedbackLinkId(value) {
  return /^[1-9]\d{0,9}$/.test(value) && Number(value) <= 2147483647 ? Number(value) : null;
}

function target(params) {
  const id = feedbackLinkId(params.get("id"));
  const reply = feedbackLinkId(params.get("reply"));
  return id ? "id=" + id + (reply ? "&reply=" + reply : "") : null;
}

export function feedbackLoginPath(pathname, search) {
  const params = new URLSearchParams(search);
  const fields = target(params);
  if (!fields) return null;
  if (pathname === "/feedback-report") return "/login?feedback=report&" + fields;
  if (pathname === "/feedback" && params.get("tab") === "assigned") return "/login?feedback=assigned&" + fields;
  if (pathname === "/feedback" && params.get("tab") === "mine") return "/login?feedback=mine&" + fields;
  return null;
}

export function feedbackAfterLogin(params) {
  const fields = target(params);
  if (!fields) return null;
  if (params.get("feedback") === "report") return "/feedback-report?" + fields;
  if (params.get("feedback") === "assigned") return "/feedback?tab=assigned&" + fields;
  if (params.get("feedback") === "mine") return "/feedback?tab=mine&" + fields;
  return null;
}
