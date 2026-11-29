/**
 * قفل‌های اپ اندروید (در Layout، فقط وقتی قابلیت اپ اندروید روشن است؛ docs/android-app.md):
 *
 * ۱. قفل مرورگر: پرسنل غیرمعاف روی گوشی اندروید (status.required از GET /mobile/me) که پرتال را در مرورگر باز کرده
 *    (نه داخل اپ) ← صفحه‌ی تمام‌صفحه با «باز کردن در اپ» (همین صفحه داخل اپ) و «دانلود اپ». سوپریوزر، معاف‌ها،
 *    آیفون و کامپیوتر قفل نمی‌شوند. صفحه‌ی ورود و صفحه‌ی عمومی دانلود (/app) بیرون از Layout‌اند و باز می‌مانند.
 *
 * ۲. قفل دسترسی‌ها داخل اپ: بخش بومی اپ هنگام ورود دسترسی‌ها را چک می‌کند؛ اگر کاربر وسط کار دسترسی موقعیت/اعلان را
 *    بگیرد یا GPS را خاموش کند، همان لحظه‌ی برگشت به اپ (visibilitychange) این بررسی‌ها انجام می‌شود:
 *    - GPS: وضعیت موقعیت‌یاب از گزارش بومی همین گوشی دریافت می‌شود.
 *    - اعلان: Notification.permission = denied (TWA اجازه‌ی اعلان را از اپ می‌گیرد).
 *    - سرور: permission_issues آخرین گزارش اپ (اپ هر ۱۵ دقیقه و با هر تغییر گزارش می‌دهد) — پشتیبان، چون همه‌ی
 *      گوشی‌ها تغییر دسترسی را همان لحظه به Chrome نمی‌دهند.
 *    دکمه‌ی «تکمیل دسترسی‌ها» صفحه‌ی دسترسی‌های بخش بومی را باز می‌کند (باید با لمس کاربر باشد). تا کامل نشدن، قفل
 *    هر ۱۵ ثانیه و با هر برگشت به اپ دوباره بررسی می‌شود.
 */
import { useCallback, useEffect, useRef, useState } from "react";
import { Box, Button, CircularProgress, Dialog, DialogTitle, DialogContent, DialogActions, Stack, Typography } from "@mui/material";
import PhoneAndroidOutlinedIcon from "@mui/icons-material/PhoneAndroidOutlined";
import LocationOffOutlinedIcon from "@mui/icons-material/LocationOffOutlined";
import FileDownloadOutlinedIcon from "@mui/icons-material/FileDownloadOutlined";
import OpenInNewOutlinedIcon from "@mui/icons-material/OpenInNewOutlined";
import { APK_DOWNLOAD_PATH, fetchMyMobileStatus } from "../api/mobile";
import { useAuth } from "../context/AuthContext";
import { isAndroidApp, isAndroidBrowser, openNativeSetup, portalAppHref } from "../utils/androidApp";
import { androidUpdateMode } from "../utils/androidRelease";
import { useLocation } from "react-router-dom";

const RECHECK_LOCKED_MS = 15_000;

function notificationsDenied() {
  try {
    return typeof Notification !== "undefined" && Notification.permission === "denied";
  } catch {
    return false;
  }
}

function FullScreen({ children }) {
  return (
    <Box
      role="alertdialog"
      sx={{
        position: "fixed",
        inset: 0,
        zIndex: (t) => t.zIndex.modal + 10,
        bgcolor: "background.default",
        display: "flex",
        alignItems: "center",
        justifyContent: "center",
        p: 3,
        pt: "calc(24px + env(safe-area-inset-top, 0px))",
        overflowY: "auto",
      }}
    >
      <Stack spacing={2} alignItems="center" sx={{ maxWidth: 420, width: "100%", textAlign: "center" }}>
        {children}
      </Stack>
    </Box>
  );
}

export default function MobileAppGate({ user }) {
  const { logout } = useAuth();
  const featureOn = Boolean(user?.mobile_app_enabled);
  const isEmployee = Boolean(user?.employee_id) && !user?.is_superuser;
  const inApp = isAndroidApp();
  const inAndroidBrowser = isAndroidBrowser();
  const { pathname } = useLocation();
  const active = (inApp || pathname !== "/app-permissions") && featureOn && (inApp || (isEmployee && inAndroidBrowser));

  const [launchAttempted, setLaunchAttempted] = useState(() => {
    try { return sessionStorage.getItem("faipco_open_attempt") === window.location.href; }
    catch { return false; }
  });
  function recordLaunchAttempt() {
    setLaunchAttempted(true);
    try { sessionStorage.setItem("faipco_open_attempt", window.location.href); }
    catch { /* In-memory feedback is sufficient when storage is unavailable. */ }
  }
  const [status, setStatus] = useState(null);
  const [localIssues, setLocalIssues] = useState([]); // بررسی همین لحظه در خود صفحه (اعلان)
  const [checking, setChecking] = useState(false);
  const checkingRef = useRef(false);

  const check = useCallback(async () => {
    if (!active || checkingRef.current) return;
    checkingRef.current = true;
    setChecking(true);
    try {
      const statusPromise = fetchMyMobileStatus().catch(() => null);
      const issues = [];
      const s = await statusPromise;
      if (inApp && s?.permission_policy?.required.notifications && !s.current_device?.status_reported_at) {
        if (notificationsDenied()) issues.push("اجازه‌ی اعلان به اپ داده نشده است");
      }
      if (s) setStatus(s);
      setLocalIssues(issues);
    } finally {
      checkingRef.current = false;
      setChecking(false);
    }
  }, [active, inApp]);

  useEffect(() => {
    check();
    const onVisible = () => document.visibilityState === "visible" && check();
    document.addEventListener("visibilitychange", onVisible);
    return () => document.removeEventListener("visibilitychange", onVisible);
  }, [check]);

  // Publication and the minimum are independent. Only enforce an update that
  // is actually available for download on this portal.
  const installed = status?.current_device?.app_version_code;
  const latest = status?.latest_release;
  const updateMode = inApp && androidUpdateMode(installed, latest?.version_code, status?.min_version_code);
  const mandatory = updateMode === "required";
  const dismissalKey = `faipco-apk-later-${status?.current_device?.id}`;
  const [dismissed, setDismissed] = useState("");
  const versionKey = `${dismissalKey}:${latest?.version_code}`;
  let alreadyDismissed = dismissed === versionKey;
  try { alreadyDismissed ||= localStorage.getItem(dismissalKey) === String(latest?.version_code); } catch { /* private mode */ }
  function dismiss() {
    if (mandatory) return;
    setDismissed(versionKey);
    try { localStorage.setItem(dismissalKey, String(latest.version_code)); } catch { /* memory fallback */ }
  }
  useEffect(() => {
    if (!inApp || !active) return;
    const id = setInterval(() => {
      if (document.visibilityState === "visible") check();
    }, status?.current_device ? 120000 : 15000);
    return () => clearInterval(id);
  }, [active, inApp, check, status?.current_device?.id]);

  const required = Boolean(status?.required) && !status?.exempt;
  const serverIssues =
    inApp && required
      ? (status?.permission_issues || [])
          .map((i) => i.label)
      : [];
  const appIssues = required || !status ? [...new Set([...localIssues, ...serverIssues])] : [];
  // معاف/غیرلازم بودن را فقط سرور می‌داند؛ تا جواب سرور نرسیده، بررسی‌های محلی هم قفل نمی‌کنند
  const appLocked = inApp && Boolean(status) && required && appIssues.length > 0;
  const browserLocked = inAndroidBrowser && required;

  // تا وقتی قفل است، هر چند ثانیه دوباره (کاربر ممکن است بدون ترک صفحه، از نوار اعلان GPS را روشن کند)
  useEffect(() => {
    if (!appLocked) return undefined;
    const timer = setInterval(check, RECHECK_LOCKED_MS);
    return () => clearInterval(timer);
  }, [appLocked, check]);

  if (!active) return null;

  if (updateMode && (mandatory || !alreadyDismissed)) return (
    <Dialog open onClose={dismiss} disableEscapeKeyDown={mandatory} fullWidth maxWidth="xs">
      <DialogTitle>نسخهٔ جدید اپلیکیشن منتشر شد</DialogTitle>
      <DialogContent>
        <Typography>{mandatory
          ? "برای ادامه استفاده از خدمات، لازم است اپلیکیشن را از طریق لینک زیر به آخرین نسخه به‌روزرسانی کنید."
          : "لطفاً از طریق لینک زیر برنامه را به‌روزرسانی کنید."}</Typography>
      </DialogContent>
      <DialogActions>
        <Button href={APK_DOWNLOAD_PATH} variant="contained">دریافت نسخهٔ {latest.version_name}</Button>
        {!mandatory && <Button onClick={dismiss}>بعداً</Button>}
      </DialogActions>
    </Dialog>
  );
  if (browserLocked) {
    return (
      <FullScreen>
        <PhoneAndroidOutlinedIcon color="primary" sx={{ fontSize: 64 }} />
        <Typography variant="h6" fontWeight={800}>
          ورود به پرتال با اپلیکیشن فایپکو
        </Typography>
        <Typography variant="body2" color="text.secondary">
          برای ادامه، پرتال را در اپلیکیشن فایپکو باز کنید. اگر هنوز آن را نصب نکرده‌اید، می‌توانید نسخهٔ اندروید را دریافت کنید.
        </Typography>
        <Button fullWidth size="large" variant="contained" startIcon={<OpenInNewOutlinedIcon />}
          href={portalAppHref()} onClick={recordLaunchAttempt}>
          باز کردن در اپلیکیشن
        </Button>
        {launchAttempted && <Typography role="status" variant="body2" color="text.secondary">
          اگر اپلیکیشن باز نشد، آن را از فهرست برنامه‌های گوشی باز کنید. اگر هنوز آن را نصب نکرده‌اید، «دانلود اپلیکیشن» را بزنید.
        </Typography>}
        <Button fullWidth variant="outlined" startIcon={<FileDownloadOutlinedIcon />} href="/app">
          دانلود اپلیکیشن
        </Button>
        <Button href="/app-permissions">دسترسی‌های وب‌اپ</Button>
        <Stack direction="row" spacing={1}>
          <Button size="small" color="inherit" onClick={logout}>
            خروج از حساب
          </Button>
        </Stack>
      </FullScreen>
    );
  }

  if (appLocked) {
    return (
      <FullScreen>
        <LocationOffOutlinedIcon color="warning" sx={{ fontSize: 64 }} />
        <Typography variant="h6" fontWeight={800}>
          دسترسی‌های اپ کامل نیست
        </Typography>
        <Box component="ul" sx={{ m: 0, pl: 0, listStyle: "none" }}>
          {appIssues.map((issue) => (
            <Typography component="li" key={issue} variant="body2" color="text.secondary" sx={{ mb: 0.5 }}>
              • {issue}
            </Typography>
          ))}
        </Box>
        <Typography variant="body2" color="text.secondary">
          برای بررسی موارد بالا، «تکمیل دسترسی‌ها» را بزنید.
        </Typography>
        <Button fullWidth size="large" variant="contained" onClick={openNativeSetup}>
          تکمیل دسترسی‌ها
        </Button>
        <Stack direction="row" spacing={1}>
          <Button size="small" onClick={check} disabled={checking} startIcon={checking ? <CircularProgress size={14} /> : null}>
            بررسی دوباره
          </Button>
          <Button size="small" color="inherit" onClick={logout}>
            خروج از حساب
          </Button>
        </Stack>
      </FullScreen>
    );
  }

  return null;
}
