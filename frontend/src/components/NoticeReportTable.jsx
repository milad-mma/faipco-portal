/**
 * جدول گزارش اطلاعیه‌های ارسالی با صفحه‌بندی سمت سرور؛ در موبایل به‌صورت کارت‌های بازشونده نمایش داده می‌شود.
 * شامل کامپوننت داخلی SentNoticeCard (کارت موبایل) و کامپوننت اصلی NoticeReportTable.
 */
import { useLayoutEffect, useRef, useState } from "react";
import {
  Alert,
  LinearProgress,
  Box,
  Button,
  Card,
  Chip,
  Collapse,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  Divider,
  IconButton,
  Stack,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TablePagination,
  TableRow,
  Tooltip,
  Typography,
  useMediaQuery,
  useTheme,
} from "@mui/material";
import VisibilityOutlinedIcon from "@mui/icons-material/VisibilityOutlined";
import ArticleOutlinedIcon from "@mui/icons-material/ArticleOutlined";
import DeleteOutlineIcon from "@mui/icons-material/DeleteOutline";
import ExpandMoreIcon from "@mui/icons-material/ExpandMore";
import { monoFontSx } from "../theme";
import NoteDialog from "./NoteDialog";
import { useAuth, useReadScope } from "../context/AuthContext";
import { cacheGeneration } from "../api/swrCache";
import { deleteNotice, payrollImpact } from "../api/notices";
import NoticeReadersDialog from "./NoticeReadersDialog";
import NoticeAttachments from "./NoticeAttachments";
import LinkifiedText from "./LinkifiedText";
import AttachFileOutlinedIcon from "@mui/icons-material/AttachFileOutlined";

// برچسب فارسی سطوح اولویت اطلاعیه
const PRIORITY_LABELS = {
  low: "کم",
  normal: "عادی",
  high: "بالا",
  urgent: "فوری",
};

const ROWS_PER_PAGE = 10; // تعداد اطلاعیه در هر صفحه (سمت سرور)
// حداکثر تعداد Chip مقصد داخل سطر جدول؛ مقصدهای بیشتر با کلیک روی «و N مورد دیگر»
// در یک Dialog قابل‌اسکرول نمایش داده می‌شوند تا سطر بیش‌ازحد بزرگ نشود.
const INLINE_TARGET_LIMIT = 3;

/**
 * کارت یک اطلاعیه‌ی ارسالی در موبایل (هم‌الگو با ReceivedNoticeCard صفحه‌ی «دریافتی»).
 * ورودی: notice، showSender، allowDelete، onShowReaders(id)، onDelete(notice)، isDeleting و renderTargets(notice).
 * به‌طور پیش‌فرض فقط هدر خلاصه (عنوان، تاریخ، اولویت) دیده می‌شود؛ با کلیک، متن، مقصدها،
 * تعداد مخاطب/دیده‌شده و دکمه‌های عملیات باز می‌شوند.
 */
function SentNoticeCard({
  notice: n,
  showSender,
  allowDelete,
  onShowReaders,
  onDelete,
  isDeleting,
  renderTargets,
}) {
  const [expanded, setExpanded] = useState(false); // باز/بسته بودن بدنه‌ی کارت

  return (
    <Card
      variant="outlined"
      sx={{
        borderRadius: 2,
        overflow: "hidden",
        opacity: n.is_deleted ? 0.6 : 1,
      }}
    >
      {/* هدر خلاصه‌ی کارت؛ کلیک روی آن بدنه را باز/بسته می‌کند */}
      <Box
        onClick={() => setExpanded((v) => !v)}
        sx={{
          p: 2,
          display: "flex",
          alignItems: "center",
          justifyContent: "space-between",
          cursor: "pointer",
          gap: 1.5,
          "&:hover": { backgroundColor: "action.hover" },
        }}
      >
        <Box sx={{ minWidth: 0, flex: 1 }}>
          <Typography
            variant="subtitle2"
            fontWeight={700}
            sx={{ wordBreak: "break-word" }}
          >
            {n.title}
          </Typography>
          <Typography variant="caption" color="text.secondary" sx={monoFontSx}>
            {new Date(n.publish_at || n.created_at).toLocaleString("fa-IR")}
          </Typography>
        </Box>
        <Stack
          direction="row"
          spacing={0.5}
          alignItems="center"
          sx={{ flexShrink: 0 }}
        >
          <Chip
            size="small"
            label={PRIORITY_LABELS[n.priority] || n.priority}
          />
          <ExpandMoreIcon
            fontSize="small"
            color="action"
            sx={{
              transform: expanded ? "rotate(180deg)" : "none",
              transition: "transform 0.15s",
            }}
          />
        </Stack>
      </Box>

      {/* بدنه‌ی بازشونده: فرستنده، متن، مقصدها، آمار و دکمه‌ها */}
      {/* unmountOnExit: بدنه (متن لینک‌دار، پیوست‌ها) فقط برای کارت باز رندر می‌شود */}
      <Collapse in={expanded} unmountOnExit>
        <Box sx={{ px: 2, pb: 2 }}>
          <Stack spacing={1}>
            {showSender && (
              <Typography variant="caption" color="text.secondary">
                فرستنده: {n.sender_name}
              </Typography>
            )}

            <Typography
              variant="body2"
              color="text.secondary"
              sx={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}
            >
              <LinkifiedText text={n.body} />
            </Typography>
            <NoticeAttachments items={n.attachment_items} />

            {renderTargets(n)}

            {/* تعداد مخاطبان، تعداد دیده‌شده و وضعیت حذف */}
            <Stack
              direction="row"
              spacing={2}
              flexWrap="wrap"
              useFlexGap
              alignItems="center"
            >
              <Typography variant="caption" sx={monoFontSx}>
                مخاطبان: {n.audience_count}
              </Typography>
              <Typography variant="caption" sx={monoFontSx}>
                دیده‌شده: {n.read_count}/{n.audience_count}
              </Typography>
              {n.is_deleted ? (
                <Chip
                  size="small"
                  color="error"
                  variant="outlined"
                  label="حذف شده"
                />
              ) : (
                <Chip
                  size="small"
                  color="success"
                  variant="outlined"
                  label="فعال"
                />
              )}
            </Stack>

            <Divider />

            {/* دکمه‌های مشاهده‌ی خوانندگان و حذف */}
            <Stack
              direction="row"
              spacing={0.5}
              justifyContent="flex-end"
              alignItems="center"
            >
              <Button
                size="small"
                startIcon={<VisibilityOutlinedIcon />}
                onClick={() => onShowReaders({ id: n.id })}
              >
                چه کسانی دیدند
              </Button>
              <Button size="small" onClick={() => onShowReaders({ id: n.id, unread: true })}>
                چه کسانی ندیده‌اند
              </Button>
              {allowDelete && !n.is_deleted && (
                <Tooltip title="حذف اطلاعیه">
                  <span>
                    <IconButton
                      size="small"
                      color="error"
                      aria-label={`حذف اطلاعیه «${n.title}»`}
                      disabled={isDeleting}
                      onClick={() => onDelete(n)}
                    >
                      <DeleteOutlineIcon fontSize="small" />
                    </IconButton>
                  </span>
                </Tooltip>
              )}
            </Stack>
          </Stack>
        </Box>
      </Collapse>
    </Card>
  );
}

/**
 * جدول گزارش اطلاعیه‌ها؛ هم برای «ارسالی من» و هم برای «گزارش کامل ادمین» استفاده می‌شود.
 * ورودی: fetchPage(page, pageSize, signal) که Promise با {items, total} برای همان صفحه برمی‌گرداند (صفحه‌بندی سمت سرور)،
 * showSender (نمایش ستون فرستنده)، allowDelete (امکان حذف) و reloadKey (تغییرش = بارگذاری مجدد و بازگشت به صفحه‌ی اول).
 * حذف همیشه Soft-Delete است: اطلاعیه از پنل مخاطبان کنار می‌رود ولی ردیفش در گزارش با برچسب «حذف شده» می‌ماند.
 * Backend حذف را برای فرستنده‌ی اطلاعیه یا ادمین مجاز می‌کند.
 */
// Reset page and dialogs in the same commit as the filter change.
export default function NoticeReportTable(props) {
  const scope = useReadScope();
  const { user } = useAuth();
  if (!user) return null;
  const key = JSON.stringify([scope, user.id, user.is_superuser, props.siteId, props.reloadKey]);
  return <ReportScope key={key} {...props} scope={scope} viewer={user} />;
}

function ReportScope(props) {
  const [page, setPage] = useState(0);
  return <ReportPage key={page} {...props} page={page} setPage={setPage} />;
}

function ReportPage({ fetchPage, showSender = false, allowDelete = false, siteId = null,
  scope, viewer, page, setPage }) {
  const theme = useTheme();
  const isMobile = useMediaQuery(theme.breakpoints.down("sm")); // زیر breakpoint sm نمای کارتی به‌جای جدول

  const [result, setResult] = useState(null);
  const [attempt, setAttempt] = useState(0);
  const active = useRef(null);
  const deleting = useRef(false);
  const [candidate, setCandidate] = useState(null);
  const [impact, setImpact] = useState(null);
  useLayoutEffect(() => {
    setImpact(null);
    if (candidate?.notice_type !== "payroll") return () => {};
    const c = new AbortController();
    payrollImpact(candidate.id, siteId, c.signal).then(x => {
      if (!c.signal.aborted) setImpact(x);
    }).catch(() => { if (!c.signal.aborted) setImpact({failed:true}); });
    return () => c.abort();
  }, [candidate, siteId]);
  const [readerList, setReaderList] = useState(null); // اطلاعیه‌ای که دیالوگ خوانندگانش باز است
  const [bodyNotice, setBodyNotice] = useState(null); // اطلاعیه‌ای که دیالوگ متن کاملش باز است
  const [targetsNotice, setTargetsNotice] = useState(null); // اطلاعیه‌ای که دیالوگ فهرست کامل مقصدهایش باز است
  const [deletingId, setDeletingId] = useState(null); // شناسه‌ی اطلاعیه‌ی در حال حذف (برای غیرفعال کردن دکمه)

  useLayoutEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    active.current = signal;
    setResult(null);
    // Defer one microtask so a StrictMode cleanup can cancel before dispatch.
    (async () => {
      await Promise.resolve();
      if (signal.aborted || scope !== cacheGeneration()) return;
      try {
        const data = await fetchPage(page + 1, ROWS_PER_PAGE, signal);
        if (!Array.isArray(data?.items) || !Number.isInteger(data.total) || data.total < 0)
          throw new Error("Invalid report");
        if (!signal.aborted && scope === cacheGeneration()) setResult(data);
      } catch {
        if (!signal.aborted && scope === cacheGeneration()) setResult({ failed: true });
      }
    })();
    return () => controller.abort();
  }, [fetchPage, page, attempt, scope]);

  if (!result) return <LinearProgress aria-label="در حال دریافت گزارش اطلاعیه‌ها" />;
  if (result.failed) return (
    <Alert severity="error" action={<Button color="inherit" onClick={() => setAttempt(n => n + 1)}>تلاش دوباره</Button>}>
      دریافت گزارش اطلاعیه‌ها ناموفق بود.
    </Alert>
  );
  const { items, total } = result;
  const canManage = n => !n.is_deleted && (viewer.is_superuser || viewer.id === n.sender_id);
  const valid = n => active.current && !active.current.aborted && scope === cacheGeneration()
    && items.includes(n) && canManage(n);
  const selected = items.find(n => n.id === readerList?.id);

  async function confirmDelete() {
    if (candidate?.notice_type === "payroll" && (!impact || impact.failed)) return;
    if (deleting.current || !allowDelete || !candidate || !valid(candidate)) return;
    deleting.current = true;
    setDeletingId(candidate.id);
    try {
      await deleteNotice(candidate.id, siteId);
      if (!valid(candidate)) return;
      setCandidate(null);
      // Soft-deleted rows stay in this report, on the same page.
      setAttempt(n => n + 1);
    } finally {
      deleting.current = false;
      if (valid(candidate)) setDeletingId(null);
    }
  }

  const dialogs = <>
    {candidate && <NoteDialog open hideNote confirmDisabled={candidate.notice_type === "payroll" && (!impact || !!impact.failed)} title="حذف اطلاعیه" confirmLabel="حذف اطلاعیه"
      warning={`${candidate.notice_type === "payroll" ? (!impact ? "در حال بررسی اثر مالی… " : impact.failed ? "بررسی مالی انجام نشد. برای تلاش دوباره پنجره را ببندید. " : `برگشت ${impact.count} پرداخت خودکار، بازگشایی ${impact.reopen} وام و حفظ ${impact.manual} پرداخت یا تصمیم قبلی. `) : ""}اطلاعیه «${candidate.title}» از پنل همهٔ دریافت‌کنندگان در تمام سایت‌ها حذف می‌شود. پیوست‌ها برای همیشه پاک می‌شوند و آمار بازدید باقی می‌ماند. ادامه می‌دهید؟`}
      onClose={() => setCandidate(null)} onConfirm={confirmDelete} />}
    {selected && <NoticeReadersDialog key={selected.id + ":" + Boolean(readerList.unread)}
      noticeId={selected.id} unread={Boolean(readerList.unread)} siteId={siteId}
      canResend={canManage(selected)} isCurrent={() => valid(selected)}
      onClose={() => setReaderList(null)} />}
  </>;

  // Chipهای مقصد یک اطلاعیه را می‌سازد (مشترک بین جدول دسکتاپ و کارت موبایل)؛
  // اگر تعداد از INLINE_TARGET_LIMIT بیشتر باشد، بقیه در Chip «و N مورد دیگر» خلاصه می‌شوند.
  function renderTargets(n) {
    if (n.targets.length <= INLINE_TARGET_LIMIT) {
      return (
        <Stack direction="row" spacing={0.5} flexWrap="wrap" useFlexGap>
          {n.targets.map((t, i) => (
            <Chip key={i} size="small" variant="outlined" label={t.label} />
          ))}
        </Stack>
      );
    }
    return (
      <Stack
        direction="row"
        spacing={0.5}
        flexWrap="wrap"
        useFlexGap
        alignItems="center"
      >
        {n.targets.slice(0, INLINE_TARGET_LIMIT - 1).map((t, i) => (
          <Chip key={i} size="small" variant="outlined" label={t.label} />
        ))}
        <Chip
          size="small"
          color="primary"
          variant="outlined"
          clickable
          onClick={() => setTargetsNotice(n)}
          label={`و ${n.targets.length - (INLINE_TARGET_LIMIT - 1)} مورد دیگر`}
        />
      </Stack>
    );
  }

  if (items.length === 0) {
    return (
      <Typography
        variant="body2"
        color="text.secondary"
        sx={{ py: 3, textAlign: "center" }}
      >
        هنوز اطلاعیه‌ای ثبت نشده.
      </Typography>
    );
  }

  // حالت موبایل: هر اطلاعیه یک کارت عمودی است تا جدول چندستونی نیاز به اسکرول افقی نداشته باشد
  if (isMobile) {
    return (
      <>
        <Stack spacing={1.5}>
          {items.map((n) => (
            <SentNoticeCard
              key={n.id}
              notice={n}
              showSender={showSender}
              allowDelete={allowDelete && canManage(n)}
              onShowReaders={setReaderList}
              onDelete={setCandidate}
              isDeleting={deletingId === n.id}
              renderTargets={renderTargets}
            />
          ))}
        </Stack>

        {/* صفحه‌بندی سمت سرور با اندازه‌ی ثابت صفحه */}
        <TablePagination
          component="div"
          count={total}
          page={page}
          onPageChange={(_, newPage) => setPage(newPage)}
          rowsPerPage={ROWS_PER_PAGE}
          rowsPerPageOptions={[ROWS_PER_PAGE]}
          labelRowsPerPage="سطر در هر صفحه"
          labelDisplayedRows={({ from, to, count }) =>
            `${from}–${to} از ${count}`
          }
        />

        {dialogs}

        {/* دیالوگ فهرست کامل مقصدهای یک اطلاعیه (قابل‌اسکرول) */}
        <Dialog
          open={Boolean(targetsNotice)}
          onClose={() => setTargetsNotice(null)}
          fullWidth
          maxWidth="xs"
        >
          <DialogTitle>
            مقصدهای اطلاعیه «{targetsNotice?.title}»
            <Typography
              variant="caption"
              color="text.secondary"
              display="block"
            >
              {targetsNotice?.targets.length} مورد
            </Typography>
          </DialogTitle>
          <DialogContent dividers sx={{ maxHeight: 400, overflowY: "auto" }}>
            <Box sx={{ display: "flex", flexWrap: "wrap", gap: 0.75 }}>
              {targetsNotice?.targets.map((t, i) => (
                <Chip key={i} size="small" variant="outlined" label={t.label} />
              ))}
            </Box>
          </DialogContent>
          <DialogActions sx={{ p: 2.5 }}>
            <Button onClick={() => setTargetsNotice(null)}>بستن</Button>
          </DialogActions>
        </Dialog>
      </>
    );
  }

  // حالت دسکتاپ/تبلت: جدول کامل

  return (
    <>
      <TableContainer tabIndex={0} role="region" aria-label="جدول اطلاعیه‌ها" sx={{ overflowX: "auto" }}>
        <Table size="small" sx={{
          tableLayout: "fixed", width: "100%",
          minWidth: 1050 + (showSender ? 128 : 0) + (allowDelete ? 54 : 0),
          "& th, & td": { px: 1, whiteSpace: "nowrap" },
          "& td": { height: 76, boxSizing: "border-box" },
        }}>
          {/* Only the title and targets divide the remaining space. */}
          <colgroup>
            <col style={{ width: 184 }} />
            {showSender && <col style={{ width: 128 }} />}
            <col />
            <col style={{ width: 52 }} />
            <col style={{ width: 86 }} />
            <col />
            <col style={{ width: 78 }} />
            <col style={{ width: 116 }} />
            <col style={{ width: 104 }} />
            <col style={{ width: 158 }} />
            {allowDelete && <col style={{ width: 54 }} />}
          </colgroup>
          {/* سرستون‌ها؛ ستون فرستنده و حذف شرطی‌اند */}
          <TableHead>
            <TableRow>
              <TableCell>تاریخ و ساعت ارسال</TableCell>
              {showSender && <TableCell>فرستنده</TableCell>}
              <TableCell>عنوان</TableCell>
              <TableCell align="center">متن</TableCell>
              <TableCell>اولویت</TableCell>
              <TableCell>مقصد(ها)</TableCell>
              <TableCell align="center">مخاطبان</TableCell>
              <TableCell align="center">دیده‌شده</TableCell>
              <TableCell align="center">وضعیت</TableCell>
              <TableCell align="center">جزئیات</TableCell>
              {allowDelete && <TableCell align="center">حذف</TableCell>}
            </TableRow>
          </TableHead>
          <TableBody>
            {items.map((n) => (
              <TableRow
                key={n.id}
                hover
                sx={n.is_deleted ? { opacity: 0.6 } : undefined}
              >
                {/* تاریخ در یک خط (نه شکسته در دو خط) */}
                <TableCell sx={{ ...monoFontSx, whiteSpace: "nowrap" }}>
                  {new Date(n.publish_at || n.created_at).toLocaleString(
                    "fa-IR",
                  )}
                </TableCell>
                {showSender && (
                  <Tooltip title={n.sender_name} describeChild>
                    <TableCell tabIndex={0} sx={{ overflow: "hidden", textOverflow: "ellipsis" }}>{n.sender_name}</TableCell>
                  </Tooltip>
                )}
                <TableCell>
                  <Box sx={{ display: "flex", alignItems: "center" }}>
                    <Tooltip title={n.title} describeChild>
                      <Typography variant="body2" noWrap tabIndex={0} sx={{ minWidth: 0 }}>{n.title}</Typography>
                    </Tooltip>
                  {n.attachment_items?.length > 0 && (
                    <AttachFileOutlinedIcon
                      fontSize="inherit"
                      sx={{
                        color: "text.secondary",
                        verticalAlign: "middle",
                        mr: 0.5,
                      }}
                      titleAccess={`${n.attachment_items.length.toLocaleString("fa-IR")} پیوست`}
                    />
                  )}
                  </Box>
                </TableCell>
                <TableCell align="center">
                  <Tooltip title="مشاهده متن کامل">
                    <IconButton size="small" onClick={() => setBodyNotice(n)}>
                      <ArticleOutlinedIcon fontSize="small" />
                    </IconButton>
                  </Tooltip>
                </TableCell>
                <TableCell>
                  <Chip
                    size="small"
                    label={PRIORITY_LABELS[n.priority] || n.priority}
                  />
                </TableCell>
                <TableCell>
                  {n.targets.length > 0 && (
                    <Stack direction="row" spacing={0.5} alignItems="center">
                      <Tooltip title={n.targets[0].label} describeChild>
                        <Chip size="small" variant="outlined" tabIndex={0} sx={{ minWidth: 0 }}
                          label={n.targets[0].label} onClick={() => setTargetsNotice(n)} />
                      </Tooltip>
                      {n.targets.length > 1 && <Chip size="small" color="primary" variant="outlined"
                        sx={{ flexShrink: 0 }} label={`+${(n.targets.length - 1).toLocaleString("fa-IR")}`}
                        aria-label="نمایش همهٔ مقصدها" onClick={() => setTargetsNotice(n)} />}
                    </Stack>
                  )}
                </TableCell>
                <TableCell sx={monoFontSx} align="center">
                  {n.audience_count}
                </TableCell>
                <TableCell sx={monoFontSx} align="center">
                  {n.read_count} / {n.audience_count}
                </TableCell>
                <TableCell align="center">
                  {n.is_deleted ? (
                    <Chip
                      size="small"
                      color="error"
                      variant="outlined"
                      label="حذف شده"
                    />
                  ) : (
                    <Chip
                      size="small"
                      color="success"
                      variant="outlined"
                      label="فعال"
                    />
                  )}
                </TableCell>
                <TableCell align="center">
                  <Stack alignItems="center">
                    <Button
                      size="small"
                      startIcon={<VisibilityOutlinedIcon />}
                      onClick={() => setReaderList({ id: n.id })}
                      sx={{ whiteSpace: "nowrap" }}
                    >
                      چه کسانی دیدند
                    </Button>
                    <Button size="small" onClick={() => setReaderList({ id: n.id, unread: true })}>
                      چه کسانی ندیده‌اند
                    </Button>
                  </Stack>
                </TableCell>
                {allowDelete && (
                  <TableCell align="center">
                    {canManage(n) && (
                      <Tooltip title="حذف اطلاعیه">
                        <span>
                          <IconButton
                            size="small"
                            color="error"
                            aria-label={`حذف اطلاعیه «${n.title}»`}
                            disabled={deletingId === n.id}
                            onClick={() => setCandidate(n)}
                          >
                            <DeleteOutlineIcon fontSize="small" />
                          </IconButton>
                        </span>
                      </Tooltip>
                    )}
                  </TableCell>
                )}
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </TableContainer>

      {/* صفحه‌بندی سمت سرور با اندازه‌ی ثابت صفحه */}
      <TablePagination
        component="div"
        count={total}
        page={page}
        onPageChange={(_, newPage) => setPage(newPage)}
        rowsPerPage={ROWS_PER_PAGE}
        rowsPerPageOptions={[ROWS_PER_PAGE]}
        labelRowsPerPage="سطر در هر صفحه"
        labelDisplayedRows={({ from, to, count }) =>
          `${from}–${to} از ${count}`
        }
      />

      {dialogs}

      {/* دیالوگ نمایش متن کامل اطلاعیه */}
      <Dialog
        open={Boolean(bodyNotice)}
        onClose={() => setBodyNotice(null)}
        fullWidth
        maxWidth="sm"
      >
        <DialogTitle>{bodyNotice?.title}</DialogTitle>
        <DialogContent>
          <Typography variant="body2" sx={{ whiteSpace: "pre-wrap" }}>
            <LinkifiedText
              text={bodyNotice?.body}
              onInternalClick={() => setBodyNotice(null)}
            />
          </Typography>
          {bodyNotice && (
            <NoticeAttachments items={bodyNotice.attachment_items} />
          )}
        </DialogContent>
        <DialogActions sx={{ p: 2.5 }}>
          <Button onClick={() => setBodyNotice(null)}>بستن</Button>
        </DialogActions>
      </Dialog>

      {/* دیالوگ فهرست کامل مقصدهای یک اطلاعیه؛ خودِ دیالوگ اسکرول می‌شود تا سطر جدول بزرگ نشود */}
      <Dialog
        open={Boolean(targetsNotice)}
        onClose={() => setTargetsNotice(null)}
        fullWidth
        maxWidth="xs"
      >
        <DialogTitle>
          مقصدهای اطلاعیه «{targetsNotice?.title}»
          <Typography variant="caption" color="text.secondary" display="block">
            {targetsNotice?.targets.length} مورد
          </Typography>
        </DialogTitle>
        <DialogContent dividers sx={{ maxHeight: 400, overflowY: "auto" }}>
          <Box sx={{ display: "flex", flexWrap: "wrap", gap: 0.75 }}>
            {targetsNotice?.targets.map((t, i) => (
              <Chip key={i} size="small" variant="outlined" label={t.label} />
            ))}
          </Box>
        </DialogContent>
        <DialogActions sx={{ p: 2.5 }}>
          <Button onClick={() => setTargetsNotice(null)}>بستن</Button>
        </DialogActions>
      </Dialog>
    </>
  );
}
