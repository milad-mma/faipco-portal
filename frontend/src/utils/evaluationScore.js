const scoreFormat = new Intl.NumberFormat("fa-IR", {
  minimumFractionDigits: 2,
  maximumFractionDigits: 2,
});

export function formatEvaluationScore(score) {
  return score == null ? "—" : scoreFormat.format(score);
}
