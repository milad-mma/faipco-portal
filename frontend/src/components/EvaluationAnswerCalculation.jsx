import { Box, Typography } from "@mui/material";
import { formatEvaluationScore as fmt } from "../utils/evaluationScore";

export default function EvaluationAnswerCalculation({ answer }) {
  const calc = answer.calculation;
  if (!calc) {
    return <Typography variant="caption" color="text.secondary">جزئیات وزن‌دهی این پاسخ در دسترس نیست.</Typography>;
  }
  return (
    <Box sx={{ mt: 1, bgcolor: "action.hover", borderRadius: 1, px: 1.5, py: 1 }}>
      <Typography variant="subtitle2">دستهٔ {calc.category}</Typography>
      <Typography variant="body2">سهم در نمرهٔ دسته: نمرهٔ پاسخ {fmt(answer.score)} × وزن سؤال {fmt(calc.question_weight)}٪ = <b>{fmt(calc.category_points)} امتیاز</b></Typography>
      <Typography variant="body2">سهم در نمرهٔ کل: سهم سؤال در دسته × وزن دسته {fmt(calc.category_weight)}٪ = <b>{fmt(calc.total_points)} امتیاز از ۱۰۰</b></Typography>
      {calc.from_form && <Typography variant="caption" color="text.secondary">وزن‌های این ارزیابی قدیمی از فرم مرتبط خوانده شده‌اند.</Typography>}
    </Box>
  );
}
