import { Box, Divider, Paper, Stack, Typography } from "@mui/material";
import { formatEvaluationScore as fmt } from "../utils/evaluationScore";

export function EvaluationAnswerGroups({ answers, children }) {
  const groups = new Map();
  for (const answer of answers) {
    const calc = answer.calculation;
    const key = calc?.category_id ?? JSON.stringify([calc?.category, calc?.category_weight]);
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(answer);
  }

  return (
    <Stack spacing={2}>
      {Array.from(groups, ([key, rows]) => {
        const calc = rows[0].calculation;
        return (
          <Paper key={key} variant="outlined" component="section" sx={{ p: 2 }}>
            <Typography variant="h6">{calc?.category || "دسته‌بندی نامشخص"}</Typography>
            {calc && <Typography variant="body2">سقف امتیاز دسته در ارزیابی کل: {fmt(calc.category_weight)} از ۱۰۰</Typography>}
            {rows.some(row => row.calculation?.from_form) && (
              <Typography variant="caption" color="text.secondary">وزن‌های تاریخی ثبت‌نشده از فرم مرتبط خوانده شده‌اند.</Typography>
            )}
            <Stack divider={<Divider flexItem />} spacing={1.5} sx={{ mt: 2 }}>
              {rows.map(children)}
            </Stack>
          </Paper>
        );
      })}
    </Stack>
  );
}

export default function EvaluationAnswerCalculation({ answer }) {
  const calc = answer.calculation;
  if (!calc) {
    return <Typography variant="caption" color="text.secondary">سهم این پاسخ در نمرهٔ کل در دسترس نیست.</Typography>;
  }
  return (
    <Box sx={{ mt: 1, bgcolor: "action.hover", borderRadius: 1, px: 1.5, py: 1 }}>
      <Typography variant="body2">امتیاز کسب‌شده در دسته: {fmt(calc.category_points)} از {fmt(calc.question_weight)} امتیاز این سؤال</Typography>
      <Typography variant="body2">سهم این پاسخ در نمرهٔ نهایی: <b>{fmt(calc.total_points)} امتیاز از ۱۰۰</b></Typography>
    </Box>
  );
}
