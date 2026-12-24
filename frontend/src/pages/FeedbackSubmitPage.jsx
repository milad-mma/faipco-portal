/**
 * صفحه انتقادات و پیشنهادات پرسنل با دو تب: «ارسال پیام» و «پیام‌های من» (?tab=mine؛ لینک اعلان پاسخ).
 * فرم شامل موضوع، عنوان و متن (همه اجباری) و گزینه ارسال ناشناس است؛
 * فعال شدن ارسال ناشناس منوط به تأیید متن اطلاع‌رسانی محرمانگی است.
 */
import { useEffect, useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import {
  Alert,
  Badge,
  Box,
  Button,
  Card,
  Checkbox,
  CircularProgress,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  FormControlLabel,
  MenuItem,
  Stack,
  TextField,
  Typography,
} from "@mui/material";
import ArrowForwardOutlinedIcon from "@mui/icons-material/ArrowForwardOutlined";
import BackLink from "../components/BackLink";
import PillTabs from "../components/PillTabs";
import { feedbackLinkId } from "../utils/feedbackLink";
import { AssignedList } from "../components/FeedbackReferral";
import { FeedbackThreadDialog } from "./FeedbackReportPage";
import MyFeedbackList from "../components/MyFeedbackList";
import { fetchFeedbackSettings, feedbackCounts, submitFeedback } from "../api/feedback";

const CATEGORY_LABELS = {  // برچسب فارسی دسته‌های پیام (کلید = مقدار ارسالی به سرور)
  complaint: "انتقاد",
  suggestion: "پیشنهاد",
  comment: "نظر",
};

// متن کوتاه شرایط محرمانگی وقتی «آشکار شدن هویت با الفاظ نامناسب» خاموش است
const ANONYMITY_NOTICE_SHORT =
  "همکار گرامی، اطمینان خاطر داشته باشید که انتقادات، پیشنهادات و نظرات شما به‌صورت کاملاً محرمانه و ناشناس ثبت شده و صرفاً در اختیار مدیر این واحد قرار خواهد گرفت.";

// متن اطلاع‌رسانی شرایط محرمانگی که پیش از فعال شدن ارسال ناشناس نمایش داده می‌شود (آشکار شدن هویت روشن)
const ANONYMITY_NOTICE_TEXT =
  "همکار گرامی، اطمینان خاطر داشته باشید که انتقادات، پیشنهادات و نظرات شما به‌صورت کاملاً محرمانه و ناشناس ثبت شده و صرفاً در اختیار مدیر این واحد قرار خواهد گرفت. بدیهی است حفظ محرمانگی و ناشناس بودن پیام‌ها، مشروط به رعایت شئونات و ادبیات مناسب در بیان نظرات است. در صورت استفاده از الفاظ رکیک، توهین‌آمیز یا ناسزا، پیام به صورت خودکار توسط سامانه بررسی شده و از حالت محرمانه و ناشناس خارج شده و هویت ارسال‌کننده قابل شناسایی خواهد بود. در این صورت، مسئولیت و عواقب ناشی از محتوای پیام بر عهده ارسال‌کننده خواهد بود.";

/**
 * کامپوننت صفحه ارسال پیام؛ کارت «انتقادات و پیشنهادات» در داشبورد شخصی به این صفحه هدایت می‌کند.
 * عنوان و متن پیام اجباری‌اند (در Backend هم FeedbackSubmitIn با min_length=1 بررسی می‌کند).
 * تیک «ارسال ناشناس» ابتدا دیالوگ متن محرمانگی را باز می‌کند و فقط با «موافقم» فعال می‌شود.
 */
export default function FeedbackSubmitPage() {
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();
  const [assigned, setAssigned] = useState(0);
  const tab = ["mine","assigned"].includes(searchParams.get("tab")) ? searchParams.get("tab") : "new"; // تب فعال از URL (لینک اعلان: ?tab=mine)
  const direct = tab === "mine" && searchParams.has("id");
  const directId = direct ? feedbackLinkId(searchParams.get("id")) : null;
  const [unread, setUnread] = useState(0); // پیام‌های با پاسخ دیده‌نشده (نشانگر تب)
  const [category, setCategory] = useState("");
  const [title, setTitle] = useState("");
  const [message, setMessage] = useState("");
  const [isAnonymous, setIsAnonymous] = useState(false);
  const [noticeDialogOpen, setNoticeDialogOpen] = useState(false);  // باز بودن دیالوگ متن محرمانگی
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [error, setError] = useState("");
  const [success, setSuccess] = useState(false);  // true = پیام ثبت شد و فرم جای خود را به پیام موفقیت می‌دهد
  const [profanityReveal, setProfanityReveal] = useState(null);  // پیش‌فرض متن کامل؛ از سرور خوانده می‌شود

  useEffect(() => {
    fetchFeedbackSettings()
      .then((d) => setProfanityReveal(d.profanity_reveal_enabled !== false))
      .catch(() => setProfanityReveal(true));
  }, []);

  useEffect(() => {

    let live = true;
    feedbackCounts().then(d => { if(live){setUnread(d.count);setAssigned(d.assigned);} }).catch(() => {});
    return () => { live = false; };
  }, [tab]);

  function changeTab(next) {
    setSearchParams(next !== "new" ? { tab: next } : {}, { replace: true });
  }

  // تیک زدن فقط دیالوگ تأیید را باز می‌کند؛ برداشتن تیک مستقیماً حالت ناشناس را خاموش می‌کند
  function handleAnonymousCheckboxChange(e) {
    if (e.target.checked) {
      if (!profanityReveal) setIsAnonymous(true);
      setNoticeDialogOpen(true);
    } else {
      setIsAnonymous(false);
    }
  }

  // پس از «موافقم» حالت ناشناس را فعال و دیالوگ را می‌بندد
  function handleAgreeToNotice() {
    setIsAnonymous(true);
    setNoticeDialogOpen(false);
  }

  // پیام را (با trim عنوان/متن) به سرور می‌فرستد؛ در صورت موفقیت فرم را خالی و پیام موفقیت را نمایش می‌دهد
  async function handleSubmit() {
    setError("");
    setIsSubmitting(true);
    try {
      await submitFeedback({ category, title: title.trim(), message: message.trim(), isAnonymous });
      setSuccess(true);
      setCategory("");
      setTitle("");
      setMessage("");
      setIsAnonymous(false);
    } catch (err) {
      setError(err.response?.data?.detail || "ارسال پیام با خطا مواجه شد.");
    } finally {
      setIsSubmitting(false);
    }
  }

  return (
    <Box sx={{ maxWidth: 640, mx: "auto" }}>
      <BackLink to="/my-dashboard" />
      <Typography variant="h5" fontWeight={700} sx={{ mb: 0.5 }}>
        انتقادات و پیشنهادات
      </Typography>
      <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
        نظر، انتقاد یا پیشنهاد خود را با ما در میان بگذارید. پاسخ بازبین در «پیام‌های من» نمایش داده می‌شود.
      </Typography>

      <PillTabs
        value={tab}
        onChange={changeTab}
        sx={{"& button":{minWidth:0,px:0.25,whiteSpace:"normal",height:42,lineHeight:1.35}}}
        tabs={[
          { key: "new", label: "ارسال پیام" },
          {
            key: "mine",
            label: (
              <Badge color="error" badgeContent={unread} invisible={!unread} sx={{ "& .MuiBadge-badge": { right: -14 } }}>
                پیام‌های من
              </Badge>
            ),
          },
          ...((assigned || tab==="assigned") ? [{key:"assigned",label:<span>ارجاع‌شده به من {assigned>0 && <strong style={{color:"#c33737"}}>({assigned.toLocaleString("fa-IR")})</strong>}</span>}] : [])
        ]}
      />
      {tab==="assigned" && (searchParams.has("id") ? (
        feedbackLinkId(searchParams.get("id")) ? <FeedbackThreadDialog assigned
          key={searchParams.get("id")} id={feedbackLinkId(searchParams.get("id"))}
          focusReply={feedbackLinkId(searchParams.get("reply"))}
          onUpdated={()=>setAssigned(n=>Math.max(0,n-1))}
          onClose={()=>changeTab("assigned")} /> :
          <Alert severity="warning" action={<Button onClick={()=>changeTab("assigned")}>بازگشت</Button>}>لینک پیام معتبر نیست.</Alert>
      ) : <AssignedList onCount={setAssigned} onOpen={id=>setSearchParams({tab:"assigned",id:String(id)},{replace:true})}/>)}


      {direct && <Button onClick={() => changeTab("mine")} sx={{ mb: 1 }}>مشاهدهٔ همهٔ پیام‌های من</Button>}
      {tab === "mine" && (direct && !directId ? (
        <Alert severity="warning">لینک پیام معتبر نیست.</Alert>
      ) : (
        <MyFeedbackList key={directId || "list"} directId={directId}
          focusReply={directId ? feedbackLinkId(searchParams.get("reply")) : null}
          onUnreadChange={setUnread} />
      ))}

      {/* کارت فرم: پس از ارسال موفق، پیام موفقیت و دکمه بازگشت جایگزین فرم می‌شود */}
      {tab === "new" && (
      <Card variant="outlined" sx={{ borderRadius: 2, p: 3 }}>
        {success ? (
          <Stack spacing={2} alignItems="flex-start">
            <Alert severity="success" sx={{ width: "100%" }}>
              پیام شما با موفقیت ثبت شد. سپاس از وقتی که گذاشتید. پاسخ احتمالی بازبین را در «پیام‌های من» می‌بینید.
            </Alert>
            <Stack direction="row" spacing={1}>
              <Button variant="outlined" onClick={() => { setSuccess(false); changeTab("mine"); }}>
                پیام‌های من
              </Button>
              <Button startIcon={<ArrowForwardOutlinedIcon />} onClick={() => navigate("/my-dashboard")}>
                بازگشت به داشبورد
              </Button>
            </Stack>
          </Stack>
        ) : (
          <Stack spacing={2.5}>
            <TextField
              select
              label="موضوع"
              value={category}
              onChange={(e) => setCategory(e.target.value)}
              fullWidth
              required
              disabled={isSubmitting}
            >
              {Object.entries(CATEGORY_LABELS).map(([value, label]) => (
                <MenuItem key={value} value={value}>
                  {label}
                </MenuItem>
              ))}
            </TextField>
            <TextField
              label="عنوان پیام"
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              fullWidth
              required
              disabled={isSubmitting}
              inputProps={{ maxLength: 255 }}
            />
            <TextField
              label="متن پیام"
              value={message}
              onChange={(e) => setMessage(e.target.value)}
              multiline
              minRows={6}
              fullWidth
              required
              disabled={isSubmitting}
              inputProps={{ maxLength: 5000 }}
            />
            {/* چک‌باکس ارسال ناشناس؛ تیک زدن آن ابتدا دیالوگ محرمانگی را باز می‌کند */}
            <FormControlLabel
              control={
                <Checkbox checked={isAnonymous} onChange={handleAnonymousCheckboxChange} disabled={isSubmitting || profanityReveal === null} />
              }
              label="ارسال به‌صورت ناشناس"
            />
            {error && <Alert severity="error">{error}</Alert>}
            <Stack direction="row" spacing={1.5}>
              <Button
                variant="contained"
                onClick={handleSubmit}
                disabled={isSubmitting || !category || !title.trim() || !message.trim()}
                startIcon={isSubmitting ? <CircularProgress size={16} color="inherit" /> : null}
              >
                {isSubmitting ? "در حال ارسال..." : "ارسال"}
              </Button>
              <Button onClick={() => navigate("/")} disabled={isSubmitting}>
                انصراف
              </Button>
            </Stack>
          </Stack>
        )}
      </Card>
      )}

      {/* دیالوگ متن محرمانگی با دکمه‌های «انصراف» و «موافقم» */}
      <Dialog open={noticeDialogOpen} onClose={() => setNoticeDialogOpen(false)} maxWidth="xs" fullWidth>
        <DialogTitle>ارسال ناشناس</DialogTitle>
        <DialogContent>
          <Typography variant="body2" sx={{ whiteSpace: "pre-line", lineHeight: 2 }}>
            {profanityReveal ? ANONYMITY_NOTICE_TEXT : ANONYMITY_NOTICE_SHORT}
          </Typography>
        </DialogContent>
        <DialogActions>
          {profanityReveal ? <>
            <Button onClick={() => setNoticeDialogOpen(false)}>انصراف</Button>
            <Button variant="contained" onClick={handleAgreeToNotice}>موافقم</Button>
          </> : <Button variant="contained" onClick={() => setNoticeDialogOpen(false)}>بستن</Button>}
        </DialogActions>
      </Dialog>
    </Box>
  );
}
