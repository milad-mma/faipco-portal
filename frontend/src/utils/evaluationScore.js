const scoreFormat = new Intl.NumberFormat("en-US", {
  useGrouping: false,
  minimumFractionDigits: 2,
  maximumFractionDigits: 2,
});

export function formatEvaluationScore(score) {
  if (score == null) return "—";
  const formatted = scoreFormat.format(score);
  const compact = formatted.replace(/\.00$/, "");
  return (compact === "-0" ? "0" : compact).replace(/\d/g, digit => "۰۱۲۳۴۵۶۷۸۹"[digit]);
}
