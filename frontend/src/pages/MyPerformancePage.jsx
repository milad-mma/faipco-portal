import EvaluationAnswerCalculation, { EvaluationAnswerGroups } from "../components/EvaluationAnswerCalculation";
import { formatEvaluationScore } from "../utils/evaluationScore";
/**
 * صفحه‌ی «ارزیابی عملکرد من» برای پرسنل.
 * سه تب دارد: نتایج ارزیابی خود کاربر (با میانگین سالانه و جزئیات سؤال‌به‌سؤال)، ارزیابی پرسنلی که کاربر باید
 * ارزیابی کند، و ارزیابی‌های سرشیفت‌های واحد (برای سرپرست). تب فعال در پارامتر ?tab= آدرس نگه داشته می‌شود
 * و دسترسی به تب نتایج با دیالوگ AccessGate کنترل می‌شود.
 */
import { Fragment, useEffect, useMemo, useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import {
  Alert,
  Box,
  Button,
  Card,
  Chip,
  CircularProgress,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  MenuItem,
  Stack,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TablePagination,
  TableRow,
  Tab,
  Tabs,
  TextField,
  Typography,
} from "@mui/material";
import {
  fetchMyEvaluationResultAnswers,
  fetchMyResultsOverview,
  fetchMyEvaluationTabs,
  fetchMyEvaluations,
  fetchMyShiftLeadEvaluations,
  reopenEvaluation,
} from "../api/evaluationProcess";
import BackLink from "../components/BackLink";
import PillTabs from "../components/PillTabs";
import AccessGateDialog from "../components/AccessGateDialog";

const STATUS_LABELS = {
  not_started: "شروع‌نشده",
  draft: "پیش‌نویس",
  submitted: "ثبت‌شده",
}; // برچسب فارسی وضعیت هر ارزیابی
const STATUS_COLORS = {
  not_started: "default",
  draft: "warning",
  submitted: "success",
}; // رنگ Chip وضعیت ارزیابی

// رنگ Chip امتیاز: ≥۷۰ سبز، ≥۵۰ نارنجی، کمتر قرمز؛ بدون امتیاز پیش‌فرض
function scoreColor(score) {
  if (score == null) return "default";
  return score >= 70 ? "success" : score >= 50 ? "warning" : "error";
}

/**
 * کارت میانگین امتیاز سالانه‌ی کاربر؛ اگر داده یا ارزیابی‌ای نباشد چیزی رندر نمی‌شود.
 */
function YearlyAverageCard({ yearlyAverage }) {
  if (!yearlyAverage || yearlyAverage.count === 0) return null;
  return (
    <Card
      variant="outlined"
      sx={{ p: 2, mb: 2, backgroundColor: "action.hover" }}
    >
      <Stack direction="row" justifyContent="space-between" alignItems="center">
        <Box>
          <Typography variant="body2" color="text.secondary">
            میانگین امتیاز من در سال {yearlyAverage.jalali_year}
          </Typography>
          <Typography variant="caption" color="text.secondary">
            بر اساس {yearlyAverage.count} ارزیابی ثبت‌شده
          </Typography>
        </Box>
        <Chip
          label={formatEvaluationScore(yearlyAverage.average_score)}
          color={scoreColor(yearlyAverage.average_score)}
          sx={{ fontSize: 18, height: 36, px: 1 }}
        />
      </Stack>
    </Card>
  );
}

// متن قابل‌نمایش پاسخ ارزیاب به یک سؤال را برمی‌گرداند؛ بسته به نوع سؤال، مقدار در فیلد
// متفاوتی ذخیره شده است (همان ساختار EvaluationAnswer در بک‌اند).
function formatAnswerValue(answer) {
  if (answer.text_value) return answer.text_value;
  if (answer.number_value != null) return String(answer.number_value);
  if (answer.date_value)
    return new Date(answer.date_value).toLocaleDateString("fa-IR");
  // برای سؤال‌های گزینه‌ای برچسب گزینه(های) انتخاب‌شده؛ اگر برچسب نباشد فقط تعداد گزینه‌ها
  if (answer.selected_option_labels?.length)
    return answer.selected_option_labels.join("، ");
  if (answer.selected_option_ids?.length)
    return `${answer.selected_option_ids.length} گزینه انتخاب شده`;
  return "—";
}

/**
 * همه‌ی گزینه‌های ممکن یک سؤال را با امتیازشان به‌صورت Chip نمایش می‌دهد و گزینه‌های انتخاب‌شده را برجسته می‌کند.
 * ورودی: options (هر گزینه با is_selected)؛ اگر فهرست خالی باشد (مثلاً گزینه‌ها دیگر موجود نیستند) چیزی رندر نمی‌شود.
 */
function AnswerOptionsList({ options }) {
  if (!options?.length) return null;
  return (
    <Stack
      direction="row"
      spacing={0.75}
      flexWrap="wrap"
      useFlexGap
      sx={{ mt: 0.75 }}
    >
      {options.map((option) => (
        <Chip
          key={option.id}
          size="small"
          label={`${option.label} (${option.score})`}
          color={option.is_selected ? "primary" : "default"}
          variant={option.is_selected ? "filled" : "outlined"}
        />
      ))}
    </Stack>
  );
}

/**
 * دیالوگ جزئیات سؤال‌به‌سؤال یک نتیجه‌ی ارزیابی کاربر (امتیاز و پاسخ هر سؤال؛ نظر ارزیاب نمایش داده نمی‌شود).
 * ورودی: result و onClose.
 */
function ResultDetailsDialog({ result, onClose }) {
  const [answers, setAnswers] = useState(null); // پاسخ‌ها؛ null = در حال بارگذاری
  const [error, setError] = useState("");

  // دریافت پاسخ‌های این نتیجه؛ در خطا فهرست خالی می‌شود
  useEffect(() => {
    fetchMyEvaluationResultAnswers(result.id)
      .then((data) => {
        if (!Array.isArray(data)) {
          setError("ساختار پاسخ جزئیات ارزیابی معتبر نیست.");
          setAnswers([]);
          return;
        }
        setAnswers(data);
      })
      .catch((err) => {
        setError(
          err.response?.data?.detail || "دریافت جزئیات با خطا مواجه شد.",
        );
        setAnswers([]);
      });
  }, [result.id]);

  return (
    <Dialog open onClose={onClose} fullWidth maxWidth="md">
      <DialogTitle>
        <Typography fontWeight={700}>{result.period_title_snapshot}</Typography>
        <Typography variant="caption" color="text.secondary">
          ارزیاب: {result.evaluator_name_snapshot} — امتیاز کل:{" "}
          {formatEvaluationScore(result.total_score)}
        </Typography>
      </DialogTitle>
      <DialogContent dividers>
        {error && (
          <Alert severity="error" sx={{ mb: 2 }}>
            {error}
          </Alert>
        )}
        {/* حالت‌ها: در حال بارگذاری، بدون جزئیات، یا فهرست پاسخ‌ها */}
        {answers === null ? (
          <Stack alignItems="center" sx={{ py: 3 }}>
            <CircularProgress size={28} />
          </Stack>
        ) : answers.length === 0 ? (
          <Typography variant="body2" color="text.secondary">
            جزئیاتی برای این ارزیابی ثبت نشده است.
          </Typography>
        ) : (
          <EvaluationAnswerGroups answers={answers}>
            {(answer) => (
              <Box key={answer.id}>
                <Stack
                  direction="row"
                  justifyContent="space-between"
                  alignItems="flex-start"
                  spacing={2}
                >
                  <Typography variant="body2" fontWeight={700} sx={{ flex: 1 }}>
                    {answer.question_text_snapshot}
                  </Typography>
                  {answer.calculation?.total_points != null && (
                    <Chip
                      size="small"
                      label={`نمره نهایی: ${formatEvaluationScore(answer.calculation.total_points)} از ۱۰۰`}
                      variant="outlined"
                    />
                  )}
                </Stack>
                <Typography
                  variant="body2"
                  color="text.secondary"
                  sx={{ mt: 0.5 }}
                >
                  پاسخ: {formatAnswerValue(answer)}
                </Typography>
                <AnswerOptionsList options={answer.available_options} />
                <EvaluationAnswerCalculation answer={answer} />
              </Box>
            )}
          </EvaluationAnswerGroups>
        )}
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose}>بستن</Button>
      </DialogActions>
    </Dialog>
  );
}

/**
 * کارت خلاصه‌ی یک نتیجه‌ی ارزیابی (دوره، ارزیاب، تاریخ، امتیاز کل و توضیح)؛ با کلیک جزئیات باز می‌شود.
 */
function ResultCard({ result, onClick }) {
  return (
    <Card
      variant="outlined"
      onClick={onClick}
      sx={{
        p: 2,
        mb: 1.5,
        borderRadius: 2,
        cursor: "pointer",
        "&:hover": { bgcolor: "action.hover" },
      }}
    >
      <Stack direction="row" justifyContent="space-between" alignItems="center">
        <Box>
          <Typography fontWeight={700}>
            {result.period_title_snapshot}
          </Typography>
          <Typography variant="caption" color="text.secondary">
            ارزیاب: {result.evaluator_name_snapshot} —{" "}
            {new Date(result.submitted_at).toLocaleDateString("fa-IR")}
          </Typography>
        </Box>
        <Chip
          label={`امتیاز: ${formatEvaluationScore(result.total_score)}`}
          color={scoreColor(result.total_score)}
        />
      </Stack>
      {result.comment && (
        <Typography variant="body2" sx={{ mt: 1 }}>
          {result.comment}
        </Typography>
      )}
      <Typography
        variant="caption"
        color="primary"
        sx={{ mt: 1, display: "block" }}
      >
        برای دیدن جزئیات سوالات کلیک کنید
      </Typography>
    </Card>
  );
}

// یک زمان‌سنج برای نزدیک‌ترین مهلت جدول، بدون درخواست دوره‌ای به سرور
function useEditClock(items) {
  const [now, setNow] = useState(Date.now);
  useEffect(() => {
    let timer;
    function update() {
      clearTimeout(timer);
      const time = Date.now();
      setNow(time);
      let next = Infinity;
      for (const item of items) {
        const deadline = Date.parse(item.edit_until);
        if (deadline > time && deadline < next) next = deadline;
      }
      if (Number.isFinite(next)) {
        timer = setTimeout(update, Math.min(next - time, 2147483647));
      }
    }
    update();
    document.addEventListener("visibilitychange", update);
    return () => {
      clearTimeout(timer);
      document.removeEventListener("visibilitychange", update);
    };
  }, [items]);
  return now;
}

/**
 * جدول صفحه‌بندی‌شده‌ی پرسنلی که کاربر باید ارزیابی کند، با فیلتر بر اساس عنوان دوره.
 * ورودی: items، periodFilter/setPeriodFilter و کال‌بک‌های onStart (شروع/ادامه) و onEdit (ویرایش یک‌باره‌ی ارزیابی ثبت‌شده).
 */
function MyPersonnelTable({
  items,
  periodFilter,
  setPeriodFilter,
  onStart,
  onEdit,
}) {
  const now = useEditClock(items);
  const periodTitles = useMemo(
    () => [...new Set(items.map((i) => i.period_title))],
    [items],
  ); // عناوین یکتای دوره‌ها برای گزینه‌های فیلتر
  const filteredItems = useMemo(() => {
    const groups = new Map();
    const filtered = items.filter(item => !periodFilter || item.period_title === periodFilter);
    for (const item of filtered.sort((a, b) => b.assignment_id - a.assignment_id)) {
      const completed = item.status === "submitted";
      const group = JSON.stringify([completed, item.period_id ?? item.period_title, item.form_id ?? item.form_title]);
      if (!groups.has(group)) groups.set(group, []);
      groups.get(group).push({ item, group, completed });
    }
    return [...groups.values()].sort((a, b) => Number(a[0].completed) - Number(b[0].completed)).flat();
  }, [items, periodFilter]);
  const [page, setPage] = useState(0);
  const [rowsPerPage, setRowsPerPage] = useState(25);

  // با تغییر فیلتر دوره، صفحه‌بندی به صفحه‌ی اول برمی‌گردد تا جدول روی صفحه‌ی بدون ردیف نماند
  useEffect(() => {
    setPage(0);
  }, [periodFilter]);

  const visibleItems = filteredItems.slice(
    page * rowsPerPage,
    page * rowsPerPage + rowsPerPage,
  ); // ردیف‌های صفحه‌ی جاری

  return (
    <Box>
      {/* فیلتر دوره */}
      <TextField
        select
        size="small"
        label="فیلتر بر اساس دوره ارزیابی"
        value={periodFilter}
        onChange={(e) => setPeriodFilter(e.target.value)}
        sx={{ minWidth: 240, mb: 2 }}
      >
        <MenuItem value="">همه دوره‌ها</MenuItem>
        {periodTitles.map((title) => (
          <MenuItem key={title} value={title}>
            {title}
          </MenuItem>
        ))}
      </TextField>

      {/* جدول پرسنل با وضعیت، امتیاز و دکمه‌های شروع/ادامه یا ویرایش، به‌همراه صفحه‌بندی */}
      <Card variant="outlined" sx={{ width: "100%", minWidth: 0, borderRadius: 2 }}>
        <TableContainer sx={{ width: "100%", overflowX: "auto" }}>
        <Table size="small" sx={{
          "& .MuiTableCell-root": { px: { xs: 0.5, sm: 2 }, py: { xs: 0.75, sm: 1 }, fontSize: { xs: 12, sm: 14 } },
          "& .MuiChip-label": { px: { xs: 0.6, sm: 1 } },
          "& .MuiButton-root": { minWidth: { xs: 0, sm: 64 }, lineHeight: 1.5 },
        }}>
          <TableHead>
            <TableRow>
              <TableCell>نام و نام خانوادگی</TableCell>
              <TableCell>وضعیت</TableCell>
              <TableCell>امتیاز</TableCell>
              <TableCell>عملیات</TableCell>
            </TableRow>
          </TableHead>
          <TableBody>
            {visibleItems.map(({ item, group, completed }, index) => (
              <Fragment key={item.assignment_id}>
                {group !== visibleItems[index - 1]?.group && (
                  <TableRow sx={{ bgcolor: "action.hover" }}>
                    <TableCell colSpan={4} component="th" sx={{ fontWeight: 700 }}>
                      {item.period_title} · {item.form_title} · {completed ? "انجام‌شده" : "در انتظار تکمیل"}
                    </TableCell>
                  </TableRow>
                )}
              <TableRow key={item.assignment_id}>
                <TableCell>
                  {item.target.first_name} {item.target.last_name}
                </TableCell>
                <TableCell>
                  <Chip
                    size="small"
                    color={STATUS_COLORS[item.status]}
                    label={STATUS_LABELS[item.status]}
                  />
                </TableCell>
                <TableCell>
                  {item.status === "submitted" && item.total_score != null ? (
                    <Chip
                      size="small"
                      color={scoreColor(item.total_score)}
                      label={formatEvaluationScore(item.total_score)}
                    />
                  ) : (
                    "—"
                  )}
                </TableCell>
                <TableCell>
                  {item.status !== "submitted" && (
                    <Button
                      size="small"
                      variant="contained"
                      onClick={() => onStart(item)}
                    >
                      {item.status === "draft"
                        ? "ادامه ارزیابی"
                        : "شروع ارزیابی"}
                    </Button>
                  )}
                  {item.status === "submitted" && !item.was_edited && Date.parse(item.edit_until) > now && (
                    <Button
                      size="small"
                      variant="outlined"
                      onClick={() => onEdit(item)}
                    >
                      ویرایش
                    </Button>
                  )}
                </TableCell>
              </TableRow>
              </Fragment>
            ))}
          </TableBody>
        </Table>
        </TableContainer>
        <TablePagination
          sx={{ "& .MuiToolbar-root": { flexWrap: "wrap", justifyContent: "center", px: 1 }, "& .MuiTablePagination-spacer": { display: { xs: "none", sm: "block" } } }}
          component="div"
          count={filteredItems.length}
          page={page}
          onPageChange={(_, newPage) => setPage(newPage)}
          rowsPerPage={rowsPerPage}
          onRowsPerPageChange={(e) => {
            setRowsPerPage(parseInt(e.target.value, 10));
            setPage(0);
          }}
          rowsPerPageOptions={[10, 25, 50, 100]}
          labelRowsPerPage="تعداد در هر صفحه:"
          labelDisplayedRows={({ from, to, count }) =>
            `${from}–${to} از ${count}`
          }
        />
      </Card>
    </Box>
  );
}

/**
 * جدول ارزیابی‌هایی که سرشیفت‌های واحد انجام داده‌اند، با دکمه‌ی ویرایش (فقط یک‌بار برای هر ارزیابی).
 * ورودی: items و onEdit.
 */
function ShiftLeadEvaluationsTable({ items, onEdit }) {
  const now = useEditClock(items);
  return (
    <TableContainer component={Card} variant="outlined">
      <Table size="small">
        <TableHead>
          <TableRow>
            <TableCell>ارزیابی‌شده</TableCell>
            <TableCell>سرشیفت (ارزیاب)</TableCell>
            <TableCell>دوره ارزیابی</TableCell>
            <TableCell>امتیاز</TableCell>
            <TableCell>عملیات</TableCell>
          </TableRow>
        </TableHead>
        <TableBody>
          {items.map((item) => (
            <TableRow key={item.evaluation_id}>
              <TableCell>{item.target_name}</TableCell>
              <TableCell>{item.shift_lead_name}</TableCell>
              <TableCell>{item.period_title}</TableCell>
              <TableCell>
                {item.total_score != null ? (
                  <Chip
                    size="small"
                    color={scoreColor(item.total_score)}
                    label={formatEvaluationScore(item.total_score)}
                  />
                ) : (
                  "—"
                )}
              </TableCell>
              <TableCell>
                {!item.was_edited && Date.parse(item.edit_until) > now && (
                  <Button
                    size="small"
                    variant="outlined"
                    onClick={() => onEdit(item)}
                  >
                    ویرایش
                  </Button>
                )}
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </TableContainer>
  );
}

const TAB_KEYS = ["results", "personnel", "shift-leads"]; // کلید تب‌ها به ترتیب ایندکس؛ همان مقدار پارامتر ?tab= در آدرس

/**
 * صفحه‌ی اصلی «ارزیابی عملکرد من».
 */
export default function MyPerformancePage() {
  const navigate = useNavigate();
  // تب فعال در آدرس صفحه (?tab=personnel و...) ذخیره می‌شود تا با رفرش یا بازگشت از صفحه‌ی ارزیابی
  // همان تب باز شود
  const [searchParams, setSearchParams] = useSearchParams();
  const requestedTab = searchParams.get("tab");
  const tab = TAB_KEYS.includes(requestedTab) ? requestedTab : "results";

  function handleTabChange(key) {
    setSearchParams(previous => {
      const next = new URLSearchParams(previous);
      next.set("tab", key);
      return next;
    });
  }

  const [results, setResults] = useState(null); // نتایج ارزیابی کاربر؛ null = در حال بارگذاری
  const [notEvaluated, setNotEvaluated] = useState([]); // دوره‌های بسته‌شده‌ای که ارزیابی نشده (پیام به جای نتیجه)
  const [detailsResult, setDetailsResult] = useState(null); // نتیجه‌ای که دیالوگ جزئیاتش باز است
  const [gate, setGate] = useState(null);
  const [gateOpen, setGateOpen] = useState(false);
  const [tabs, setTabs] = useState(null);
  const [resultsError, setResultsError] = useState("");
  const [pending, setPending] = useState(null); // ارزیابی‌هایی که کاربر باید انجام دهد؛ null = در حال بارگذاری
  const [shiftLeadEvaluations, setShiftLeadEvaluations] = useState(null); // ارزیابی‌های انجام‌شده توسط سرشیفت‌های واحد کاربر
  const [periodFilter, setPeriodFilter] = useState(""); // عنوان دوره‌ی فیلتر جدول پرسنل؛ خالی = همه
  const [yearlyAverage, setYearlyAverage] = useState(null);
  const [error, setError] = useState("");

  // ارزیابی‌هایی که کاربر باید انجام دهد را دریافت می‌کند
  function loadPending() {
    fetchMyEvaluations()
      .then((data) => {
        if (!Array.isArray(data)) {
          setError("ساختار پاسخ ارزیابی‌های در انتظار معتبر نیست.");
          setPending([]);
          return;
        }
        setPending(data);
      })
      .catch((err) =>
        setError(
          err.response?.data?.detail ||
            "دریافت ارزیابی‌های من با خطا مواجه شد.",
        ),
      );
  }

  // ارزیابی‌های سرشیفت‌ها را دریافت می‌کند؛ در خطا فهرست خالی می‌شود
  function loadShiftLeadEvaluations() {
    fetchMyShiftLeadEvaluations()
      .then((data) => setShiftLeadEvaluations(Array.isArray(data) ? data : []))
      .catch(() => setShiftLeadEvaluations([]));
  }

  useEffect(() => {
    let active = true;
    fetchMyEvaluationTabs()
      .then(data => { if (active) setTabs(data); })
      .catch(() => { if (active) setError("دریافت فهرست تب‌های ارزیابی ناموفق بود."); });
    return () => { active = false; };
  }, []);

  useEffect(() => {
    if (tab === "personnel") loadPending();
    if (tab === "shift-leads") loadShiftLeadEvaluations();
  }, [tab]);

  useEffect(() => {
    if (tab !== "results") return;
    const controller = new AbortController();
    let loading = false;
    async function refresh() {
      if (loading || document.visibilityState === "hidden") return;
      loading = true;
      try {
        const data = await fetchMyResultsOverview({ signal: controller.signal });
        if (controller.signal.aborted) return;
        setResults(data.results);
        setNotEvaluated(data.not_evaluated);
        setYearlyAverage(data.yearly_average);
        setGate(null);
        setGateOpen(false);
        setResultsError("");
      } catch (err) {
        if (controller.signal.aborted) return;
        const detail = err.response?.data?.detail;
        const blocked = err.response?.status === 403 && detail?.gate;
        setResults(null);
        setNotEvaluated([]);
        setYearlyAverage(null);
        setDetailsResult(null);
        setGate(blocked ? detail : null);
        setGateOpen(Boolean(blocked));
        setResultsError(blocked ? "" : "دریافت نتایج ارزیابی با خطا مواجه شد.");
      } finally {
        loading = false;
      }
    }
    refresh();
    window.addEventListener("focus", refresh);
    document.addEventListener("visibilitychange", refresh);
    return () => {
      controller.abort();
      window.removeEventListener("focus", refresh);
      document.removeEventListener("visibilitychange", refresh);
    };
  }, [tab]);

  // به صفحه‌ی پر کردن ارزیابی برای این تخصیص می‌رود
  function handleStart(item) {
    navigate(`/my-performance/evaluate/${item.assignment_id}`);
  }

  // ارزیابی ثبت‌شده را برای ویرایش باز می‌کند و به صفحه‌ی پر کردن آن می‌رود
  async function handleEdit(item) {
    setError("");
    try {
      await reopenEvaluation(item.evaluation_id);
      navigate(`/my-performance/evaluate/${item.assignment_id}`);
    } catch (err) {
      setError(
        err.response?.data?.detail ||
          "بازکردن ارزیابی برای ویرایش با خطا مواجه شد.",
      );
      loadPending();
    }
  }

  // ارزیابی سرشیفت را باز می‌کند و با evaluationId به صفحه‌ی ویرایش می‌رود
  async function handleEditShiftLeadEvaluation(item) {
    setError("");
    try {
      await reopenEvaluation(item.evaluation_id);
      navigate(`/my-performance/edit-evaluation/${item.evaluation_id}`);
    } catch (err) {
      setError(
        err.response?.data?.detail ||
          "بازکردن ارزیابی برای ویرایش با خطا مواجه شد.",
      );
      loadShiftLeadEvaluations();
    }
  }

  const hasPersonnel = Boolean(pending?.length ?? tabs?.personnel_count);
  useEffect(() => {
    if (tab === "personnel" && pending?.length === 0) {
      const next = new URLSearchParams(searchParams);
      next.set("tab", "results");
      setSearchParams(next, { replace: true });
    }
  }, [tab, pending, searchParams, setSearchParams]);

  const pendingCount = pending?.filter(item => item.status !== "submitted").length ?? tabs?.pending_count;
  const hasShiftLeadEvaluations = Boolean(shiftLeadEvaluations?.length ?? tabs?.has_shift_leads);

  return (
    <Box sx={{ maxWidth: 1100, mx: "auto" }}>
      {/* سربرگ: بازگشت به داشبورد و عنوان صفحه */}
      <BackLink to="/my-dashboard" />
      <Typography variant="h5" fontWeight={700} sx={{ mb: 2 }}>
        ارزیابی عملکرد من
      </Typography>

      {error && (
        <Alert severity="error" sx={{ mb: 2 }}>
          {error}
        </Alert>
      )}

      {/* تب‌ها: کلیدها همان TAB_KEYS هستند تا با پارامتر ?tab= در URL هم‌راستا بمانند
          (لینک «انجام ارزیابی‌ها» در دیالوگ محدودیت دسترسی از آن استفاده می‌کند) */}
      <PillTabs
        value={tab}
        onChange={handleTabChange}
        tabs={[
          { key: "results", label: "نتایج ارزیابی من" },
          ...(hasPersonnel ? [{
            key: "personnel",
            label:
              pendingCount > 0
                ? `ارزیابی پرسنل من (${pendingCount})`
                : "ارزیابی پرسنل من",
          }] : []),
          ...(hasShiftLeadEvaluations
            ? [{ key: "shift-leads", label: "ارزیابی‌های سرشیفت‌ها" }]
            : []),
        ]}
      />

      {/* تب نتایج: میانگین سالانه و کارت هر نتیجه */}
      {tab === "results" && (
        <Box>
          <YearlyAverageCard yearlyAverage={yearlyAverage} />
          {notEvaluated.map((n) => (
            <Alert key={n.period_id} severity="warning" sx={{ mb: 1.5 }}>
              {n.message}
            </Alert>
          ))}
          {resultsError && <Alert severity="error">{resultsError}</Alert>}
          {results === null ? (
            gate ? <Button onClick={() => setGateOpen(true)}>مشاهده پیش‌نیاز دسترسی</Button>
              : resultsError ? null : <CircularProgress size={24} aria-label="دریافت نتایج ارزیابی" />
          ) : results.length === 0 ? (
            notEvaluated.length > 0 ? null : (
            <Typography variant="body2" color="text.secondary">
              هنوز هیچ ارزیابی‌ای برای شما ثبت نشده است.
            </Typography>
            )
          ) : (
            results.map((result) => (
              <ResultCard
                key={result.id}
                result={result}
                onClick={() => setDetailsResult(result)}
              />
            ))
          )}
        </Box>
      )}

      {/* تب ارزیابی پرسنل من */}
      {tab === "personnel" && pending === null && !error && <CircularProgress size={24} />}
      {tab === "personnel" && pending?.length > 0 && (
        <MyPersonnelTable
          items={pending}
          periodFilter={periodFilter}
          setPeriodFilter={setPeriodFilter}
          onStart={handleStart}
          onEdit={handleEdit}
        />
      )}

      {/* تب ارزیابی‌های سرشیفت‌ها */}
      {tab === "shift-leads" && shiftLeadEvaluations === null && <CircularProgress size={24} />}
      {tab === "shift-leads" && shiftLeadEvaluations?.length > 0 && (
        <Box>
          <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
            هر ارزیابی ثبت‌شده توسط سرشیفت‌های واحد شما فقط یک‌بار و تا پایان مهلت دورهٔ فعال قابل ویرایش است.
          </Typography>
          <ShiftLeadEvaluationsTable
            items={shiftLeadEvaluations}
            onEdit={handleEditShiftLeadEvaluation}
          />
        </Box>
      )}

      {/* دیالوگ جزئیات نتیجه‌ی انتخاب‌شده */}
      {detailsResult && (
        <ResultDetailsDialog
          result={detailsResult}
          onClose={() => setDetailsResult(null)}
        />
      )}

      {/* دیالوگ محدودیت دسترسی: فقط تب «نتایج» مشروط است؛ تب «پرسنل من» همیشه باز می‌ماند
          تا کاربر بتواند ارزیابی‌های انجام‌نشده را تکمیل کند و محدودیت برطرف شود */}
      <AccessGateDialog
        open={tab === "results" && gateOpen}
        gate={gate?.gate}
        message={gate?.message}
        onClose={() => setGateOpen(false)}
      />
    </Box>
  );
}
