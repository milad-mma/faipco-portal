/**
 * صفحه گزارش «انتقادات و پیشنهادات» در پنل ادمین.
 * شامل فهرست صفحه‌بندی‌شده پیام‌ها با فیلتر سمت سرور (فرستنده/سایت/موضوع/ناشناس/وضعیت/بازه تاریخ شمسی)،
 * گفتگوی هر پیام (پاسخ با نام بازبین؛ فرستنده‌ی ناشناس همچنان بی‌نام) برای دارنده‌ی feedback.reply،
 * و برای Admin، تب مدیریت کلمات نامناسب که ناشناس بودن پیام را لغو می‌کنند.
 */
import FeedbackText from "../components/FeedbackText";
import { useEffect, useState } from "react";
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
  FormControlLabel,
  IconButton,
  Stack,
  Switch,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
  TextField,
  Typography,
} from "@mui/material";
import DeleteOutlineIcon from "@mui/icons-material/DeleteOutline";
import ForumOutlinedIcon from "@mui/icons-material/ForumOutlined";
import PillTabs from "../components/PillTabs";
import { ReferralPanel } from "../components/FeedbackReferral";
import { apiClient } from "../api/client";
import AnonymousName from "../components/AnonymousName";
import { maskFeedbackSender } from "../utils/feedbackIdentity";
import FeedbackThread, {
  FEEDBACK_STATUS_COLORS,
} from "../components/FeedbackThread";
import { useSearchParams } from "react-router-dom";
import { feedbackLinkId } from "../utils/feedbackLink";
import { useAuth } from "../context/AuthContext";
import { useFeedbackList, statusText, WaitTime } from "../components/FeedbackFilters";

import {
  addProhibitedPhrase,
  deleteFeedback,
  deleteProhibitedPhrase,
  fetchFeedbackSettings,
  fetchFeedbackThread,
  fetchProhibitedPhrases,
  replyToFeedback,
  saveFeedbackSettings,
  setFeedbackStatus,
} from "../api/feedback";
import ModuleNotificationTemplates from "../components/ModuleNotificationTemplates";

const CATEGORY_LABELS = {
  // برچسب فارسی دسته‌های پیام
  complaint: "انتقاد",
  suggestion: "پیشنهاد",
  comment: "نظر",
};

/**
 * کامپوننت اصلی صفحه؛ برای Admin، یا دارنده مجوز feedback.view (سایت‌محور) یا feedback.view_all (سراسری).
 *
 * منطق محرمانگی در Backend پیاده شده و این صفحه فقط پاسخ API را نمایش می‌دهد: Admin همیشه
 * sender_name واقعی را می‌گیرد؛ برای دارنده مجوز (غیر Admin)، در پیام‌های ناشناسِ بدون الفاظ
 * نامناسب sender_name برابر null است و «ناشناس» نمایش داده می‌شود.
 *
 * فیلترها به Backend فرستاده می‌شوند (فیلتر سمت سرور) و فیلتر تاریخ با دراپ‌داون روز/ماه/سال شمسی است.
 * تب «مدیریت کلمات نامناسب» فقط برای Admin نمایش داده می‌شود.
 */
export default function FeedbackReportPage() {
  const { user } = useAuth();
  const [tab, setTab] = useState("messages"); // "messages" | "prohibited-words"

  const [params, setParams] = useSearchParams();
  if (params.has("id")) {
    const id = feedbackLinkId(params.get("id"));
    const reply = feedbackLinkId(params.get("reply"));
    const close = () => {
      const next = new URLSearchParams(params);
      next.delete("id");
      next.delete("reply");
      setTab("messages");
      setParams(next, { replace: true });
    };
    if (!id) return <Alert severity="warning" action={<Button onClick={close}>همه پیام‌ها</Button>}>لینک پیام معتبر نیست.</Alert>;
    return <FeedbackThreadDialog key={id} id={id} focusReply={reply} onClose={close} />;
  }

  return (
    <Box>
      <Typography variant="h5" fontWeight={700} sx={{ mb: 0.5 }}>
        انتقادات و پیشنهادات
      </Typography>
      <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
        {user?.is_superuser
          ? "همه پیام‌های سازمان — فرستنده همیشه قابل‌مشاهده است."
          : "پیام‌های سایت‌های تحت مدیریت شما"}
      </Typography>

      {/* تب‌ها فقط برای Admin (کاربر عادی فقط فهرست پیام‌ها را می‌بیند) */}
      {user?.is_superuser && (
        <PillTabs
          value={tab}
          onChange={setTab}
          tabs={[
            { key: "messages", label: "پیام‌ها" },
            { key: "prohibited-words", label: "مدیریت کلمات نامناسب" },
          ]}
        />
      )}

      {tab === "messages" && (
        <FeedbackMessagesList canDelete={Boolean(user?.is_superuser)} />
      )}
      {tab === "prohibited-words" && user?.is_superuser && (
        <ProhibitedWordsManager />
      )}
      <ModuleNotificationTemplates
        module="feedback"
        title="متن اعلان‌های انتقادات و پیشنهادات"
      />
    </Box>
  );
}

function FeedbackMessagesList({ canDelete }) {
  const {items: messages, controls, pager, refresh} = useFeedbackList();
  const [openThreadId, setOpenThreadId] = useState(null);
  const [error,setError] = useState("");

  async function handleDelete(id) {
    if (!window.confirm("این پیام از فهرست شما و فرستنده حذف شود؟")) return;
    try {
      setError("");
      await deleteFeedback(id);
      refresh();
    } catch (err) {
      setError(err.response?.data?.detail || "حذف با خطا مواجه شد.");
    }
  }

  return (
    <Box>
      {controls}
      {error && (
        <Alert severity="error" sx={{ mb: 2 }}>
          {error}
        </Alert>
      )}

      {/* حالت‌های بارگذاری، خالی، یا فهرست کارت پیام‌ها به‌همراه صفحه‌بندی */}
      {messages === null ? (
        <Box sx={{ display: "flex", justifyContent: "center", py: 6 }}>
          <CircularProgress />
        </Box>
      ) : messages.length === 0 ? (
        <Card
          variant="outlined"
          sx={{ p: 4, borderRadius: 2, textAlign: "center" }}
        >
          <Typography variant="body2" color="text.secondary">
            پیامی یافت نشد.
          </Typography>
        </Card>
      ) : (
        <Stack spacing={1.5}>
          {messages.map((m) => {
            // پاسخ تازه از فرستنده (گفتگوی باز): کارت با حاشیه و پس‌زمینه‌ی نارنجی و بالای فهرست (ترتیب از سرور)
            const needsAction = m.awaiting_reviewer && m.reply_count > 0;
            return (
              <Card
                key={m.id}
                variant="outlined"
                sx={{
                  borderRadius: 2,
                  p: 2,
                  ...(needsAction && {
                    borderColor: "warning.main",
                    borderWidth: 2,
                    bgcolor: (t) =>
                      t.palette.mode === "dark"
                        ? "rgba(255,167,38,0.10)"
                        : "#fff8e1",
                  }),
                }}
              >
                <Stack
                  direction="row"
                  justifyContent="space-between"
                  alignItems="center"
                  spacing={1}
                >
                  <Typography
                    variant="body2"
                    fontWeight={700}
                    sx={{
                      overflow: "hidden",
                      textOverflow: "ellipsis",
                      whiteSpace: "nowrap",
                    }}
                  >
                    {m.sender_name && maskFeedbackSender(m) ? (
                      <AnonymousName />
                    ) : (
                      m.sender_name || "ناشناس"
                    )}
                  </Typography>
                  <Typography
                    variant="caption"
                    color="text.secondary"
                    sx={{ flexShrink: 0, whiteSpace: "nowrap" }}
                  >
                    {new Date(m.created_at).toLocaleString("fa-IR")}
                  </Typography>
                </Stack>

                {/* برچسب‌های موضوع/سایت/الفاظ نامناسب و دکمه حذف */}
                <Stack
                  direction="row"
                  justifyContent="space-between"
                  alignItems="center"
                  sx={{ mt: 0.5, mb: 1 }}
                >
                  <Stack
                    direction="row"
                    spacing={1}
                    alignItems="center"
                    flexWrap="wrap"
                    useFlexGap
                  >
                    <Chip
                      size="small"
                      label={CATEGORY_LABELS[m.category] || m.category}
                      color="primary"
                      variant="outlined"
                    />
                    {m.site_name && (
                      <Chip
                        size="small"
                        label={m.site_name}
                        variant="outlined"
                      />
                    )}
                    <Chip
                      size="small"
                      label={statusText(m)}
                      color={m.awaiting_reviewer ? "warning" : FEEDBACK_STATUS_COLORS[m.status] || "default"} sx={m.referral_name && ["new","in_review"].includes(m.status) ? {bgcolor:"#007677",color:"white"} : undefined}
                    />
                    <WaitTime message={m} />
                    {m.referral_name && <Typography variant="caption" color="text.secondary">
                      ارجاع به {m.referral_name} · {new Date(m.referred_at).toLocaleString("fa-IR")}
                    </Typography>}
                    {m.contains_profanity && (
                      <Chip
                        size="small"
                        label="حاوی الفاظ نامناسب — هویت آشکار شد"
                        color="warning"
                      />
                    )}
                  </Stack>
                  <Stack direction="row" spacing={0.5} alignItems="center">
                    <Button
                      size="small"
                      color={needsAction ? "warning" : "primary"}
                      variant={needsAction ? "contained" : "text"}
                      startIcon={<ForumOutlinedIcon />}
                      onClick={() => setOpenThreadId(m.id)}
                    >
                      {m.reply_count
                        ? `گفتگو (${m.reply_count.toLocaleString("fa-IR")})`
                        : m.can_reply
                          ? "پاسخ"
                          : "گفتگو"}
                    </Button>
                    {canDelete && (
                      <IconButton
                        size="small"
                        color="error"
                        onClick={() => handleDelete(m.id)}
                        aria-label="حذف پیام"
                      >
                        <DeleteOutlineIcon fontSize="small" />
                      </IconButton>
                    )}
                  </Stack>
                </Stack>

                {m.title && (
                  <Typography
                    variant="subtitle2"
                    fontWeight={700}
                    sx={{ mb: 0.5 }}
                  >
                    <FeedbackText text={m.title} marks={m.title_marks} />
                  </Typography>
                )}
                <Typography variant="body2" sx={{ whiteSpace: "pre-wrap" }}>
                  <FeedbackText text={m.message} marks={m.message_marks} />
                </Typography>
              </Card>
            );
          })}
          {pager}
        </Stack>
      )}

      {openThreadId !== null && (
        <FeedbackThreadDialog
          id={openThreadId}
          onClose={() => setOpenThreadId(null)}
          onUpdated={refresh}
        />
      )}
    </Box>
  );
}

/**
 * دیالوگ گفتگوی یک پیام برای بازبین. پاسخ و تغییر وضعیت فقط اگر Backend برای این پیام can_reply=true داده باشد
 * (مجوز feedback.reply برای سایت فرستنده). هویت فرستنده‌ی ناشناس در پیام و پاسخ‌هایش پنهان می‌ماند.
 * ورودی: id پیام، onClose، onUpdated(message) برای به‌روزرسانی کارت فهرست.
 */
export function FeedbackThreadDialog({ assigned = false, id, focusReply, onClose, onUpdated }) {
  const [thread, setThread] = useState(null); // { message, replies }؛ null = در حال بارگذاری
  const [error, setError] = useState("");
  const [isChangingStatus, setIsChangingStatus] = useState(false);

  useEffect(() => {
    (assigned ? apiClient.get("/feedback/assigned/"+id).then(r=>r.data) : fetchFeedbackThread(id))
      .then(setThread)
      .catch((err) =>
        setError(err.response?.data?.detail || "دریافت گفتگو با خطا مواجه شد."),
      );
  }, [id, assigned]);

  function applyThread(data) {
    setThread(data);
    onUpdated?.(data.message);
  }

  async function handleStatus(status) {
    setError("");
    setIsChangingStatus(true);
    try {
      applyThread(await setFeedbackStatus(id, status));
    } catch (err) {
      setError(err.response?.data?.detail || "تغییر وضعیت با خطا مواجه شد.");
    } finally {
      setIsChangingStatus(false);
    }
  }

  const m = thread?.message;
  const closed = m?.status === "closed";

  return (
    <Dialog open onClose={onClose} maxWidth="sm" fullWidth>
      <DialogTitle sx={{ pb: 1 }}>
        <Stack
          direction="row"
          justifyContent="space-between"
          alignItems="center"
          spacing={1}
        >
          <span>گفتگو</span>
          {m && (
            <Chip
              size="small"
              label={statusText(m)}
              color={m.awaiting_reviewer ? "warning" : FEEDBACK_STATUS_COLORS[m.status] || "default"} sx={m.referral_name && ["new","in_review"].includes(m.status) ? {bgcolor:"#007677",color:"white"} : undefined}
            />
          )}
        </Stack>
      </DialogTitle>
      <DialogContent dividers>
        {error && (
          <Alert severity="error" sx={{ mb: 1.5 }}>
            {error}
          </Alert>
        )}
        {thread === null && !error ? (
          <Box sx={{ display: "flex", justifyContent: "center", py: 4 }}>
            <CircularProgress size={24} />
          </Box>
        ) : (
          m && (
            <Stack spacing={2}>
              {/* پیام اصلی */}
              <Box
                sx={{
                  p: 1.5,
                  borderRadius: 2,
                  border: 1,
                  borderColor: "divider",
                }}
              >
                <Stack
                  direction="row"
                  justifyContent="space-between"
                  spacing={1}
                  sx={{ mb: 0.5 }}
                >
                  <Typography variant="caption" fontWeight={700}>
                    {m.sender_name && maskFeedbackSender(m) ? (
                      <AnonymousName />
                    ) : (
                      m.sender_name || "ناشناس"
                    )}
                  </Typography>
                  <Typography variant="caption" color="text.secondary">
                    {new Date(m.created_at).toLocaleString("fa-IR")}
                  </Typography>
                </Stack>
                {m.title && (
                  <Typography
                    variant="subtitle2"
                    fontWeight={700}
                    sx={{ mb: 0.5 }}
                  >
                    <FeedbackText text={m.title} marks={m.title_marks} />
                  </Typography>
                )}
                <Typography variant="body2" sx={{ whiteSpace: "pre-wrap" }}>
                  <FeedbackText text={m.message} marks={m.message_marks} />
                </Typography>
              </Box>
              {m.can_reply && (
                <Typography variant="caption" color="text.secondary">
                  پاسخ شما با نام خودتان برای فرستنده نمایش داده می‌شود.
                  {maskFeedbackSender(m) && " از فرستندهٔ ناشناس نخواهید خودش را معرفی کند."}
                </Typography>
              )}
              <ReferralPanel thread={thread} assigned={assigned} onUpdate={applyThread} />
              <FeedbackThread
                showMarks
                hideSenderName={maskFeedbackSender(m)}
                focusReply={focusReply}
                replies={thread.replies}
                allowTemplates
                canReply={m.can_reply}
                closed={closed}
                onSend={async (body) =>
                  applyThread(assigned ? (await apiClient.post("/feedback/assigned/"+id+"/replies", {body})).data : await replyToFeedback(id, body))
                }
              />
            </Stack>
          )
        )}
      </DialogContent>
      <DialogActions sx={{ flexWrap: "wrap", gap: 0.5 }}>
        {!assigned && m?.can_reply && (
          <>
            {m.awaiting_reviewer && (
              <Button
                size="small"
                disabled={isChangingStatus}
                onClick={() => handleStatus("in_review")}
              >
                در دست بررسی
              </Button>
            )}
            {closed ? (
              <Button
                size="small"
                disabled={isChangingStatus}
                onClick={() =>
                  handleStatus("in_review")
                }
              >
                بازگشایی
              </Button>
            ) : (
              <Button
                size="small"
                color="warning"
                disabled={isChangingStatus}
                onClick={() => handleStatus("closed")}
              >
                بستن گفتگو
              </Button>
            )}
          </>
        )}
        <Box sx={{ flexGrow: 1 }} />
        <Button onClick={onClose}>بستن پنجره</Button>
      </DialogActions>
    </Dialog>
  );
}

/**
 * مدیریت فهرست کلمات/عبارات نامناسب (فقط Admin): نمایش، افزودن و حذف.
 * پیامی که یکی از این عبارات را داشته باشد، حتی اگر ناشناس ارسال شده باشد هویت فرستنده‌اش آشکار می‌شود.
 */
function ProhibitedWordsManager() {
  const [phrases, setPhrases] = useState(null); // فهرست عبارات؛ null = در حال بارگذاری
  const [newPhrase, setNewPhrase] = useState("");
  const [error, setError] = useState("");
  const [isSaving, setIsSaving] = useState(false);
  const [revealEnabled, setRevealEnabled] = useState(null); // آشکار شدن هویت با الفاظ نامناسب؛ null = در حال بارگذاری

  useEffect(() => {
    fetchFeedbackSettings()
      .then((d) => setRevealEnabled(d.profanity_reveal_enabled !== false))
      .catch(() => setRevealEnabled(true));
  }, []);

  // روشن/خاموش کردن کل قابلیت آشکار شدن هویت
  async function handleToggleReveal(e) {
    const next = e.target.checked;
    setError("");
    try {
      const d = await saveFeedbackSettings(next);
      setRevealEnabled(d.profanity_reveal_enabled);
    } catch (err) {
      setError(err.response?.data?.detail || "ذخیره‌ی تنظیم با خطا مواجه شد.");
    }
  }

  // فهرست عبارات را از سرور می‌گیرد
  function loadPhrases() {
    fetchProhibitedPhrases()
      .then(setPhrases)
      .catch((err) =>
        setError(err.response?.data?.detail || "دریافت فهرست با خطا مواجه شد."),
      );
  }

  // بارگذاری اولیه فهرست
  useEffect(() => {
    loadPhrases();
  }, []);

  // عبارت جدید (trim شده) را اضافه و فهرست را تازه می‌کند
  async function handleAdd() {
    if (!newPhrase.trim()) return;
    setIsSaving(true);
    setError("");
    try {
      await addProhibitedPhrase(newPhrase.trim());
      setNewPhrase("");
      loadPhrases();
    } catch (err) {
      setError(err.response?.data?.detail || "افزودن با خطا مواجه شد.");
    } finally {
      setIsSaving(false);
    }
  }

  // عبارت را حذف و فهرست را تازه می‌کند
  async function handleDelete(id) {
    try {
      await deleteProhibitedPhrase(id);
      loadPhrases();
    } catch (err) {
      setError(err.response?.data?.detail || "حذف با خطا مواجه شد.");
    }
  }

  return (
    <Card variant="outlined" sx={{ borderRadius: 2, p: 3 }}>
      {revealEnabled !== null && (
        <Box sx={{ mb: 2, p: 1.5, borderRadius: 2, bgcolor: "action.hover" }}>
          <FormControlLabel
            control={
              <Switch checked={revealEnabled} onChange={handleToggleReveal} />
            }
            label={
              revealEnabled
                ? "آشکار شدن هویت با الفاظ نامناسب: روشن"
                : "آشکار شدن هویت با الفاظ نامناسب: خاموش"
            }
          />
          <Typography
            variant="caption"
            color="text.secondary"
            sx={{ display: "block" }}
          >
            خاموش: هیچ پیام ناشناسی به‌خاطر الفاظ نامناسب آشکار نمی‌شود
            (پیام‌های قبلی هم)، برچسب «حاوی الفاظ نامناسب» نمایش داده نمی‌شود و
            در صفحه‌ی ارسال، متن شرایط ناشناس فقط جمله‌ی اول (محرمانه بودن) را
            نشان می‌دهد.
          </Typography>
        </Box>
      )}
      <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
        اگر متن یک پیام حاوی هرکدام از این کلمات/عبارات باشد، آن پیام حتی اگر
        «ناشناس» ارسال شده باشد، هویت فرستنده‌اش برای دارنده مجوز مشاهده هم
        بدون کلیک نمایش داده می‌شود{revealEnabled === false ? " (فعلاً خاموش است)" : ""}.
      </Typography>

      {error && (
        <Alert severity="error" sx={{ mb: 2 }}>
          {error}
        </Alert>
      )}

      {/* فرم افزودن عبارت جدید */}
      <Stack direction="row" spacing={1.5} sx={{ mb: 3 }}>
        <TextField
          size="small"
          fullWidth
          placeholder="یک کلمه یا عبارت..."
          value={newPhrase}
          onChange={(e) => setNewPhrase(e.target.value)}
          disabled={isSaving}
        />
        <Button
          variant="contained"
          onClick={handleAdd}
          disabled={isSaving || !newPhrase.trim()}
        >
          افزودن
        </Button>
      </Stack>

      {/* جدول عبارات (یا حالت بارگذاری/خالی) */}
      {phrases === null ? (
        <Box sx={{ display: "flex", justifyContent: "center", py: 4 }}>
          <CircularProgress size={24} />
        </Box>
      ) : phrases.length === 0 ? (
        <Typography variant="body2" color="text.secondary">
          فهرست خالی است.
        </Typography>
      ) : (
        <TableContainer>
          <Table size="small">
            <TableHead>
              <TableRow>
                <TableCell>عبارت</TableCell>
                <TableCell align="left">عملیات</TableCell>
              </TableRow>
            </TableHead>
            <TableBody>
              {phrases.map((p) => (
                <TableRow key={p.id} hover>
                  <TableCell>{p.phrase}</TableCell>
                  <TableCell align="left">
                    <IconButton
                      size="small"
                      color="error"
                      onClick={() => handleDelete(p.id)}
                      aria-label="حذف"
                    >
                      <DeleteOutlineIcon fontSize="small" />
                    </IconButton>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </TableContainer>
      )}
    </Card>
  );
}
