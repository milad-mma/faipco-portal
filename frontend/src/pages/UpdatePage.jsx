// صفحه‌ی بررسی و اعمال آپدیت پرتال.
// نسخه‌ی فعلی را با آخرین نسخه‌ی GitHub مقایسه می‌کند، در صورت وجود آپدیت با تأیید رمز عبور
// آن را اعمال و لاگ نصب را زنده نمایش می‌دهد؛ ویرایشگر اعلان تغییرات و کارت بررسی‌های پروژه هم در همین صفحه است.
import { useEffect, useState } from "react";
import {
  Alert,
  Box,
  Button,
  Card,
  CircularProgress,
  FormControlLabel,
  Radio,
  RadioGroup,
  Stack,
  TextField,
  Typography,
} from "@mui/material";
import SystemUpdateAltOutlinedIcon from "@mui/icons-material/SystemUpdateAltOutlined";
import CheckCircleOutlineIcon from "@mui/icons-material/CheckCircleOutline";
import RefreshOutlinedIcon from "@mui/icons-material/RefreshOutlined";
import { applyUpdate, fetchDeploymentVersion, checkForUpdate, fetchUpdateStatus } from "../api/system";
import { monoFontSx } from "../theme";
import AnnouncementSettings from "../components/AnnouncementSettings";
import ProjectChecksCard from "../components/ProjectChecksCard";
import InstallReport from "../components/InstallReport";
import AppCacheCard from "../components/AppCacheCard";
import { useAuth } from "../context/AuthContext";
import { setPortalUpdateActivity } from "../utils/serviceWorker";

const MODES = {
  auto: { title: "به‌روزرسانی هوشمند", phrase: "UPDATE", hint: "مقصد کانال بررسی می‌شود. اگر همان نسخه تأیید شود، نیازی به نصب مجدد نیست. در غیر این صورت ممکن است سرویس موقتاً قطع شود." },
  check: { title: "بررسی سلامت", phrase: "CHECK", local: true, hint: "نسخهٔ نصب‌شده و سرویس‌ها بررسی می‌شوند. نصب، مهاجرت و راه‌اندازی مجدد انجام نمی‌شود." },
  repair: { title: "تعمیر نسخهٔ فعلی", phrase: "REPAIR", local: true, hint: "در صورت نیاز سرویس متوقف‌شده راه‌اندازی می‌شود یا همین نسخه دوباره ساخته می‌شود. ممکن است سرویس موقتاً قطع شود. نسخهٔ جدید دریافت نمی‌شود." },
  force: { title: "نصب مجدد کامل", phrase: "FORCE", hint: "حتی اگر نسخه سالم باشد، مقصد کانال دوباره نصب می‌شود. تغییرات محلی سورس ممکن است از بین بروند. مهاجرت و راه‌اندازی مجدد انجام می‌شود. ابتدا پشتیبان را بررسی کنید." },
};
const POLL_INTERVAL_MS = 3000;  // فاصله‌ی پرسیدن وضعیت آپدیت از سرور
const MAX_POLL_ATTEMPTS = 120; // حداکثر تعداد پرسش وضعیت (حدود ۶ دقیقه، چون Build فرانت‌اند زمان‌بر است)

function InstalledVersion({ result }) {
  if (!result) return null;
  const version = result.current_version;
  const hashVersion = /^[a-f0-9]{7,40}$/i.test(version || "");
  const commit = (result.current_commit || (hashVersion ? version : "")).slice(0, 12);
  const label = hashVersion || version === "untagged" ? "تگ نسخه مشخص نیست" : version;
  return <>
    {label && <bdi style={monoFontSx}>{label}</bdi>}
    {commit && <> · کامیت <bdi dir="ltr" style={monoFontSx}>{commit}</bdi></>}
  </>;
}

// کامپوننت صفحه‌ی آپدیت؛ ورودی ندارد.
// هنگام بارگذاری وجود آپدیت را بررسی می‌کند و فرم اعمال آپدیت را فقط در صورت وجود نسخه‌ی جدید نشان می‌دهد.
// ادمین کل: آپدیت + کش + اعلان تغییرات + بررسی‌ها؛ دارنده‌ی فقط system.cache_bust: تنها کارت پاک‌کردن کش.
export default function UpdatePage() {
  const { user } = useAuth();
  if (user?.is_superuser) return <UpdateAdminPage />;
  return (
    <Box sx={{ maxWidth: 640, mx: "auto" }}>
      <Typography variant="h5" fontWeight={700} sx={{ mb: 3 }}>
        نگهداری اپلیکیشن
      </Typography>
      <Card variant="outlined" sx={{ borderRadius: 2, p: 3 }}>
        <AppCacheCard />
      </Card>
    </Box>
  );
}

function UpdateAdminPage() {
  const [checkResult, setCheckResult] = useState(null); // خروجی checkForUpdate | null
  const [isChecking, setIsChecking] = useState(true);

  const [mode, setMode] = useState("auto");
  const operation = MODES[mode];
  const target = operation.local ? checkResult?.local_target : checkResult;
  const ready = Boolean(!isChecking && target?.signature && target?.target_commit && (operation.local || checkResult?.checked));
  const CONFIRM_PHRASE = operation.phrase;
  const [confirmText, setConfirmText] = useState("");
  const [password, setPassword] = useState("");
  const [isUpdating, setIsUpdating] = useState(false);
  const [updateResult, setUpdateResult] = useState(null); // { success, message } | null
  const [updateLog, setUpdateLog] = useState("");  // خروجی زنده‌ی اسکریپت نصب

  // The admin's server deployment temporarily restarts FastAPI. This is not
  // an internet outage and must not trigger the global offline warning.
  useEffect(() => {
    setPortalUpdateActivity("server-deployment", isUpdating && mode !== "check");
    return () => setPortalUpdateActivity("server-deployment", false);
  }, [isUpdating, mode]);

  // وجود نسخه‌ی جدید را از سرور می‌پرسد؛ در صورت خطا نتیجه را checked=false می‌گذارد
  function runCheck() {
    setIsChecking(true);
    setConfirmText("");
    setPassword("");
    checkForUpdate()
      .then(setCheckResult)
      .catch(() => checkForUpdate(true).then(setCheckResult).catch(() => setCheckResult({ checked: false })))
      .finally(() => setIsChecking(false));
  }

  useEffect(() => {
    // بررسی آپدیت هنگام باز شدن صفحه
    runCheck();
  }, []);

  // وضعیت آپدیت را هر چند ثانیه می‌پرسد و لاگ را نمایش می‌دهد.
  // ورودی: تعداد تلاش‌های باقی‌مانده. با موفقیت صفحه را بازخوانی می‌کند؛ با خطا یا اتمام تلاش‌ها نتیجه را نشان می‌دهد.
  async function pollUpdateStatus(attemptsLeft, runId) {
    if (attemptsLeft <= 0) {
      setUpdateResult({
        success: false,
        message: "بعد از چند دقیقه هنوز نتیجه مشخص نشد — لطفاً دستی از سرور چک کنید: sudo cat /var/log/faipco-install.log",
      });
      setIsUpdating(false);
      return;
    }
    try {
      const status = await fetchUpdateStatus(runId);
      if (status.run_id !== runId) {
        setUpdateResult({ success: false, message: "نتیجهٔ این اجرا در دسترس نیست. گزارش اجرای دیگر به این درخواست نسبت داده نمی‌شود." });
        setIsUpdating(false);
        return;
      }
      setUpdateLog(status.log || "");
      if (status.is_finished) {
        if (!status.report || status.report.target !== target.target_commit || status.report.mode !== mode) {
          setUpdateResult({ success: false, message: "گزارش با درخواست فعلی مطابقت ندارد. پیش از تلاش مجدد وضعیت سرور را بررسی کنید." });
          setIsUpdating(false);
          return;
        }
        const active = await fetchDeploymentVersion();
        if (active.commit !== target.target_commit || active.running_commit !== target.target_commit) {
          setUpdateResult({ success: false, message: "نسخهٔ فعال سرور با کامیت تأییدشده تطبیق ندارد. لاگ نصب را بررسی کنید." });
          setIsUpdating(false);
          return;
        }
        const report = status.report?.target === active.commit ? status.report : null;
        setUpdateResult({ success: true, report, message: "نسخهٔ فعال تأیید شد." });
        setIsUpdating(false);
        if (mode !== "check") setTimeout(() => window.location.reload(), 2000);
        return;
      }
      if (status.is_failed) {
        const stage = {
          disk_check: "فضای ذخیره‌سازی", credentials: "خوانایی اطلاعات رمزگذاری‌شده",
          direct_ssl: "بررسی گواهی HTTPS", selection: "انتخاب نسخه", prerequisites: "آماده‌سازی پیش‌نیازها",
          frontend_build: "ساخت و بررسی رابط کاربری", checkout: "تطبیق سورس",
          backend_setup: "آماده‌سازی بک‌اند", schema_check: "بررسی نسخه دیتابیس",
          migration: "ارتقای دیتابیس", metadata: "ثبت نسخه", services: "راه‌اندازی سرویس‌ها",
          activation: "فعال‌سازی رابط کاربری", verification: "تطبیق نسخه فعال",
        }[status.failed_phase];
        const detail = status.failed_phase === "frontend_build"
          ? "ارتقای دیتابیس در این اجرا شروع نشد و رابط جدید منتشر نشد."
          : "بازگشت کامل تأیید نشده است. قبل از اقدام مجدد، نسخه سورس، دیتابیس، سرویس و رابط فعال را در لاگ بررسی کنید.";
        setUpdateResult({ success: false, report: status.report, message: `${operation.title}${stage ? " در مرحله «" + stage + "»" : ""} متوقف شد. ${detail}` });
        setIsUpdating(false);
        return;
      }
      if (status.is_unknown) {
        // فرآیند تمام شده و سرویس جواب می‌دهد، ولی پیام نهایی در لاگ ثبت نشده (نسخه‌ی قدیمی install.sh)
        setUpdateResult({
          success: false,
          message: "نتیجهٔ آپدیت قابل تأیید نیست. پیش از اجرای دوباره، لاگ نصب و نسخه‌های فعال را بررسی کنید.",
        });
        setIsUpdating(false);

        return;
      }
      setTimeout(() => pollUpdateStatus(attemptsLeft - 1, runId), POLL_INTERVAL_MS);
    } catch {
      // در زمان Stop/Start سرویس، درخواست موقتاً پاسخ نمی‌گیرد؛ بدون نمایش خطا دوباره تلاش می‌شود
      setTimeout(() => pollUpdateStatus(attemptsLeft - 1, runId), POLL_INTERVAL_MS);
    }
  }

  // عبارت تأیید و رمز عبور را بررسی می‌کند، درخواست آپدیت را می‌فرستد و پیگیری وضعیت را شروع می‌کند؛
  // رمز عبور در هر حالت از فرم پاک می‌شود
  async function handleUpdate() {
    setUpdateResult(null);
    setUpdateLog("");
    if (confirmText !== CONFIRM_PHRASE) {
      setUpdateResult({ success: false, message: `برای تأیید، دقیقاً «${CONFIRM_PHRASE}» را تایپ کنید.` });
      return;
    }
    if (!password) {
      setUpdateResult({ success: false, message: "رمز عبور فعلی خودتان را وارد کنید." });
      return;
    }
    if (!ready || isUpdating) return;
    setIsUpdating(true);
    try {
      const job = await applyUpdate(confirmText, password, target, mode);
      if (!job?.run_id) {
        setUpdateResult({ success: false, message: "شناسهٔ اجرا دریافت نشد. پیش از تلاش مجدد وضعیت سرور را بررسی کنید." });
        setIsUpdating(false);
        return;
      }
      pollUpdateStatus(MAX_POLL_ATTEMPTS, job.run_id);
    } catch (err) {
      setUpdateResult({ success: false, message: err.response?.data?.detail || "آپدیت با خطا مواجه شد." });
      setIsUpdating(false);
    } finally {
      setPassword("");
      setConfirmText("");
    }
  }

  return (
    <Box sx={{ maxWidth: 640, mx: "auto" }}>
      <Typography variant="h5" fontWeight={700} sx={{ mb: 0.5 }}>
        بررسی و اعمال آپدیت
      </Typography>
      <Typography variant="body2" color="text.secondary" sx={{ mb: 3 }}>
        نسخه فعلی را با آخرین نسخه منتشرشده در GitHub مقایسه می‌کند و در صورت وجود آپدیت، امکان
        نصب آن را مستقیم از همین‌جا می‌دهد.
      </Typography>
      {/* کانال آپدیت فعال سرور (تگ یا شاخه) */}
      {checkResult?.update_channel && (
        <Alert severity={checkResult.update_channel === "tag" ? "info" : "warning"} sx={{ mb: 3 }}>
          {checkResult.update_channel === "tag" ? (
            <>
              کانال آپدیت: <strong>ریلیز (تگ)</strong> — آخرین انتشار پایدار گیت‌هاب برای نصب پیشنهاد می‌شود.
            </>
          ) : (
            <>
              کانال آپدیت: <strong>شاخه (هر push)</strong> — آخرین commit شاخه نصب می‌شود، حتی اگر هنوز تگ/ریلیز
              نشده باشد. مناسب سرور تست؛ برای سرور اصلی در <code>backend/.env</code> مقدار{" "}
              <code>UPDATE_CHANNEL=tag</code> بگذارید.
            </>
          )}
        </Alert>
      )}

      {/* کارت نتیجه‌ی بررسی: در حال بررسی / خطای اتصال / نسخه‌ی جدید / به‌روز بودن */}
      <Card variant="outlined" sx={{ p: 3, borderRadius: 3, mb: 3 }}>
        {isChecking ? (
          <Stack direction="row" spacing={1.5} alignItems="center">
            <CircularProgress size={20} />
            <Typography variant="body2" color="text.secondary">
              در حال بررسی...
            </Typography>
          </Stack>
        ) : !checkResult?.checked ? (
          <Stack spacing={1.5}>
            <Alert severity="warning">
              {checkResult?.error || "امکان بررسی آپدیت نبود."} نسخهٔ فعال:{" "}
              <InstalledVersion result={checkResult} />
            </Alert>
            <Box>
              <Button size="small" startIcon={<RefreshOutlinedIcon />} disabled={isUpdating} onClick={runCheck}>
                دوباره امتحان کن
              </Button>
            </Box>
          </Stack>
        ) : checkResult.has_update ? (
          <Stack spacing={1.5}>
            <Alert severity="info" icon={<SystemUpdateAltOutlinedIcon />}>
              نسخهٔ قابل نصب <strong style={monoFontSx}>{checkResult.latest_version}</strong> در دسترس است — نسخه فعلی
              شما: <InstalledVersion result={checkResult} />
            </Alert>
            <Typography variant="caption">کامیت نسخهٔ قابل نصب: <code>{checkResult.target_commit}</code></Typography>
            {checkResult.release_url && (
              <Typography variant="caption">
                <a href={checkResult.release_url} target="_blank" rel="noopener noreferrer">
                  مشاهده جزئیات این نسخه در GitHub
                </a>
              </Typography>
            )}
          </Stack>
        ) : (
          <Stack direction="row" spacing={1.5} alignItems="center">
            <CheckCircleOutlineIcon color="success" />
            <Typography variant="body2">
              شما آخرین نسخه را دارید (<InstalledVersion result={checkResult} />)
            </Typography>
          </Stack>
        )}
      </Card>

      {!isUpdating && !updateResult && <InstallReport report={checkResult?.last_install} history />}
      {updateResult?.report && <InstallReport report={updateResult.report} />}

      <Card variant="outlined" sx={{ p: { xs: 2, sm: 3 }, borderRadius: 3 }}>
          <Typography id="maintenance-title" variant="h6" fontWeight={700}>عملیات نگهداری پرتال</Typography>
          <RadioGroup aria-labelledby="maintenance-title" value={mode}
            sx={{ display: "grid", gridTemplateColumns: { xs: "1fr", sm: "1fr 1fr" }, my: 1 }}
            onChange={event => {
              setMode(event.target.value);
              setPassword("");
              setConfirmText("");
              setUpdateLog("");
              setUpdateResult(null);
            }}>
            {Object.entries(MODES).map(([key, item]) => (
              <FormControlLabel key={key} value={key} disabled={isUpdating}
                sx={{ m: 0 }} control={<Radio size="small" />}
                label={<Typography variant="body2">{item.title} <bdi>({key})</bdi></Typography>} />
            ))}
          </RadioGroup>
          <Alert severity={mode === "force" ? "error" : mode === "repair" ? "warning" : "info"} sx={{ mb: 2 }}>
            {operation.hint}
            {ready && <div>{operation.local ? "کامیت نصب‌شده" : "کامیت مقصد"} <bdi dir="ltr">{target.target_commit.slice(0, 12)}</bdi></div>}
            {!isChecking && !ready && <div>{operation.local ? "نسخهٔ محلی تأیید نشد." : "مقصد کانال تأیید نشد. بررسی سلامت و تعمیر محلی را می‌توانید جداگانه انتخاب کنید."}</div>}
          </Alert>
          {!updateResult?.report && updateLog.includes("[FAIPCO-TLS] RENEWAL_FAILED") && (
            <Alert severity="warning" sx={{ mb: 2 }}>
              تمدید گواهی HTTPS انجام نشد. گواهی فعلی هنوز معتبر است. پیش از انقضا، وضعیت تمدید خودکار را بررسی کنید.
            </Alert>
          )}
          {updateResult?.success && (
            <Alert severity={updateResult.report ? "info" : "success"} role="status" sx={{ mb: 2 }}>
              {!updateResult.report && updateResult.message} {mode === "check" ? "بررسی سلامت پایان یافت." : "صفحه به‌طور خودکار بازخوانی می‌شود."}
            </Alert>
          )}

          {isUpdating && !updateResult && (
            <Alert severity="info" icon={<CircularProgress size={18} />} sx={{ mb: 2 }}>
              {operation.title} در حال اجراست. وضعیت به‌طور خودکار بررسی می‌شود.
            </Alert>
          )}

          {/* لاگ زنده‌ی نصب (چپ‌چین) */}
          {updateLog && (
            <Box
              sx={{
                mb: 2,
                p: 2,
                borderRadius: 2,
                backgroundColor: "rgba(22, 50, 79, 0.06)",
                ...monoFontSx,
                fontSize: 12,
                whiteSpace: "pre-wrap",
                maxHeight: 260,
                overflowY: "auto",
              }}
              // direction/textAlign در style خطی تعریف می‌شوند چون stylis-plugin-rtl مقادیر sx را قرینه می‌کند
              dir="ltr"
              style={{ direction: "ltr", textAlign: "left" }}
            >
              {updateLog}
            </Box>
          )}

          {(!updateResult?.success || mode === "check") && (
              <Stack spacing={2}>
                <TextField
                  label="رمز عبور فعلی شما"
                  type="password"
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  fullWidth
                  disabled={isUpdating}
                  helperText="برای تأیید اضافی — مستقل از ورود فعلی‌تان"
                />
                <TextField
                  label={`برای تأیید، «${CONFIRM_PHRASE}» را تایپ کنید`}
                  value={confirmText}
                  onChange={(e) => setConfirmText(e.target.value)}
                  fullWidth
                  disabled={isUpdating}
                />
                <Box>
                  {updateResult && !updateResult.success && (
                    <Alert severity="error" sx={{ mb: 2 }}>
                      {updateResult.message}
                    </Alert>
                  )}
                  <Button
                    variant="contained"
                    color="warning"
                    startIcon={isUpdating ? <CircularProgress size={18} color="inherit" /> : <SystemUpdateAltOutlinedIcon />}
                    onClick={handleUpdate}
                    disabled={!ready || isUpdating || confirmText !== CONFIRM_PHRASE || !password}
                  >
                    {isUpdating ? "در حال اجرا…" : "تأیید و " + operation.title}
                  </Button>
                </Box>
              </Stack>
          )}
      </Card>

      {/* نوسازی نسخه ذخیره‌شده اپ برای کاربران، بدون انتشار Build جدید */}
      <Card variant="outlined" sx={{ borderRadius: 2, p: 3, mt: 3 }}>
        <AppCacheCard />
      </Card>

      {/* ویرایشگر اعلان تغییرات برای اطلاع‌رسانی تغییرات نسخه به کاربران پس از آپدیت */}
      <Card variant="outlined" sx={{ borderRadius: 2, p: 3, mt: 3 }}>
        <AnnouncementSettings />
      </Card>

      {/* کارت بررسی‌های وضعیت پروژه */}
      <ProjectChecksCard />
    </Box>
  );
}
