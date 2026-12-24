import { feedbackAfterLogin } from "../utils/feedbackLink";
/**
 * صفحه ورود یکپارچه پرتال (مدیران با نام کاربری/رمز، پرسنل با کد پرسنلی/کد ملی).
 * چیدمان دوپانلی: پنل فرم (در موبایل با هدر برند) و پنل معرفی خدمات (فقط دسکتاپ).
 * شامل «مرا به خاطر بسپار»، پیشنهاد نصب PWA، حالت آفلاین، درخواست مجوز اعلان پس از ورود
 * و دیالوگ مسدودسازی IP/VPN هنگام پاسخ ۴۰۳.
 */
import { useEffect, useState } from "react";
import {
  useNavigate,
  useSearchParams,
  Link as RouterLink,
} from "react-router-dom";
import {
  Alert,
  Box,
  Button,
  Checkbox,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  FormControlLabel,
  IconButton,
  InputAdornment,
  Link,
  Paper,
  Stack,
  TextField,
  ThemeProvider,
  Typography,
} from "@mui/material";
import GetAppOutlinedIcon from "@mui/icons-material/GetAppOutlined";
import VpnLockOutlinedIcon from "@mui/icons-material/VpnLockOutlined";
import WifiOffOutlinedIcon from "@mui/icons-material/WifiOffOutlined";
import RefreshOutlinedIcon from "@mui/icons-material/RefreshOutlined";
import PersonOutlineIcon from "@mui/icons-material/PersonOutline";
import LockOutlinedIcon from "@mui/icons-material/LockOutlined";
import VisibilityOutlinedIcon from "@mui/icons-material/VisibilityOutlined";
import VisibilityOffOutlinedIcon from "@mui/icons-material/VisibilityOffOutlined";
import EventNoteOutlinedIcon from "@mui/icons-material/EventNoteOutlined";
import DescriptionOutlinedIcon from "@mui/icons-material/DescriptionOutlined";
import CampaignOutlinedIcon from "@mui/icons-material/CampaignOutlined";
import { useAuth } from "../context/AuthContext";
import { useOnlineStatus } from "../context/OnlineStatusContext";
import { enablePushNotifications, isPushSupported } from "../utils/push";
import {
  getIsInstallable,
  isIos,
  isRunningStandalone,
  promptPwaInstall,
} from "../utils/pwaInstall";
import { fetchAppVersion } from "../api/system";
import { modernLightTheme } from "../theme";
import { LOGIN_BACKGROUND_URL } from "../api/system";
import { useBranding } from "../context/BrandingContext";
import BrandLogo, {
  desktopPanelBackground,
  surfaceTitleSx,
} from "../components/BrandLogo";
import CaptchaField from "../components/CaptchaField";
import { fetchCaptchaStatus, requestMobileCode } from "../api/auth";
import { fetchLatestRelease } from "../api/mobile";
import { isAndroidBrowser } from "../utils/androidApp";

// فهرست خدمات نمایش‌داده‌شده در پنل معرفی دسکتاپ
const PROMO_FEATURES = [
  { icon: <EventNoteOutlinedIcon fontSize="small" />, label: "درخواست مرخصی" },
  {
    icon: <DescriptionOutlinedIcon fontSize="small" />,
    label: "فیش حقوق و کارکرد",
  },
  {
    icon: <CampaignOutlinedIcon fontSize="small" />,
    label: "اطلاعیه‌ها و ابلاغیه‌های سازمانی",
  },
];

function latinDigits(value) {
  return value
    .replace(/[۰-۹]/g, (d) => String(d.charCodeAt(0) - 0x06f0))
    .replace(/[٠-٩]/g, (d) => String(d.charCodeAt(0) - 0x0660))
    .trim();
}

const REMEMBERED_USERNAME_KEY = "faipco_remembered_username"; // کلید localStorage برای نام کاربری ذخیره‌شده

// کامپوننت صفحه ورود؛ ورودی ندارد. پس از ورود موفق به صفحه اصلی هدایت می‌کند
export default function LoginPage() {
  const { login, loginWithMobile, user } = useAuth();
  const { loginTitle, loginSubtitle, surfaces } = useBranding();
  const cfg = surfaces.login; // تنظیمات برندینگ سطح «login» (پس‌زمینه، نمایش عنوان/زیرعنوان)
  const headerTitle = loginTitle;
  const headerSubtitle = loginSubtitle;
  const navigate = useNavigate();
  const { isOnline, isChecking, recheck } = useOnlineStatus();
  // client.js پس از باطل شدن نشست این دستگاه (ورود دستگاه جدید، خروج از راه دور، تغییر رمز) با
  // ?reason=signed_out به اینجا می‌فرستد تا کاربر بداند چرا دوباره باید وارد شود
  const [searchParams] = useSearchParams();
  const notice = searchParams.get("notice");
  const destination = /^[1-9]\d{0,9}$/.test(notice || "") ? "/notices/" + notice : feedbackAfterLogin(searchParams) || "/";
  const signedOutRemotely = searchParams.get("reason") === "signed_out";

  const [username, setUsername] = useState(
    () => localStorage.getItem(REMEMBERED_USERNAME_KEY) || "",
  ); // مقدار اولیه از نام کاربری ذخیره‌شده
  const [step, setStep] = useState("mobile");
  const [mobile, setMobile] = useState("");
  const [code, setCode] = useState("");
  const [retryAt, setRetryAt] = useState(0);
  const [secondsLeft, setSecondsLeft] = useState(0);
  const identifier = step === "password" ? username : mobile;

  useEffect(() => {
    if (!retryAt) return;
    function tick() {
      const seconds = Math.max(0, Math.ceil((retryAt - Date.now()) / 1000));
      setSecondsLeft(seconds);
      if (!seconds) setRetryAt(0);
    }
    tick();
    const timer = setInterval(tick, 500);
    return () => clearInterval(timer);
  }, [retryAt]);

  const [password, setPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [rememberMe, setRememberMe] = useState(true); // «مرا به خاطر بسپار»؛ پیش‌فرض روشن
  const [error, setError] = useState("");
  const [vpnBlockedMessage, setVpnBlockedMessage] = useState(""); // متن دیالوگ مسدودسازی IP؛ رشته خالی = دیالوگ بسته
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [captchaVisible, setCaptchaVisible] = useState(false); // سرور بعد از چند تلاش ناموفق کپچا می‌خواهد
  const [captcha, setCaptcha] = useState(null); // { captcha_id, captcha_answer }
  const [captchaReload, setCaptchaReload] = useState(0); // کپچا یک‌بارمصرف است؛ بعد از هر تلاش ناموفق تازه می‌شود

  // بعد از رفرش صفحه هم اگر این IP یا این شناسه به آستانه‌ی کپچا رسیده باشد، کپچا از همان ابتدا نمایش داده شود.
  // با باز شدن صفحه و با تغییر شناسه (با تأخیر ۵۰۰ میلی‌ثانیه) بررسی می‌شود؛ کپچای نمایش‌داده‌شده پنهان نمی‌شود.
  useEffect(() => {
    if (captchaVisible) return undefined;
    const timer = setTimeout(() => {
      fetchCaptchaStatus(identifier.trim())
        .then(({ required }) => {
          if (required) setCaptchaVisible(true);
        })
        .catch(() => {});
    }, 500);
    return () => clearTimeout(timer);
  }, [identifier, captchaVisible]);
  const [canInstall, setCanInstall] = useState(getIsInstallable()); // مرورگر امکان نصب PWA را اعلام کرده است
  const [appVersion, setAppVersion] = useState("");
  // مرورگر گوشی اندروید و اپ اندروید منتشر شده: به‌جای «نصب اپلیکیشن» (PWA)، دانلود اپ اندروید (پرتال روی
  // گوشی اندروید فقط داخل اپ باز می‌شود). قابلیت اپ خاموش باشد ← 404 ← همان دکمه‌ی PWA
  const [androidRelease, setAndroidRelease] = useState(null);
  useEffect(() => {
    if (!isAndroidBrowser()) return;
    fetchLatestRelease()
      .then((release) => setAndroidRelease(release || null))
      .catch(() => {});
  }, []);

  useEffect(() => {
    // اگر Session کاربر در پس‌زمینه معتبر تشخیص داده شود (مثلاً بعد از قطعی موقت اینترنت
    // که با توکن موجود خودکار دوباره تأیید می‌شود؛ AuthContext)، بدون نیاز به ورود
    // مجدد همان لحظه به صفحه اصلی هدایت می‌شود.
    if (user) {
      navigate(destination, { replace: true });
    }
  }, [user, navigate, destination]);

  useEffect(() => {
    // دریافت شماره نسخه برنامه؛ خطا (مثلاً در دسترس نبودن Backend) بی‌صدا نادیده گرفته
    // می‌شود و فقط شماره نسخه نمایش داده نمی‌شود
    fetchAppVersion()
      .then(setAppVersion)
      .catch(() => {});
  }, []);

  // گوش دادن به رویداد pwa-installable-changed تا دکمه نصب با تغییر امکان نصب به‌روز شود
  useEffect(() => {
    function handleInstallableChange() {
      setCanInstall(getIsInstallable());
    }
    window.addEventListener("pwa-installable-changed", handleInstallableChange);
    handleInstallableChange();
    return () =>
      window.removeEventListener(
        "pwa-installable-changed",
        handleInstallableChange,
      );
  }, []);

  const showIosHint = !canInstall && isIos() && !isRunningStandalone(); // راهنمای نصب دستی فقط در iOS و وقتی برنامه نصب‌شده اجرا نمی‌شود

  // پنجره نصب PWA مرورگر را نمایش می‌دهد
  async function handleInstallClick() {
    await promptPwaInstall();
  }

  // ارسال فرم ورود: ورود، ذخیره/حذف نام کاربری طبق «مرا به خاطر بسپار»، درخواست مجوز اعلان
  // و هدایت به صفحه اصلی؛ خطای ۴۰۳ (IP غیرمجاز) در دیالوگ جدا و بقیه خطاها بالای فرم نمایش داده می‌شوند
  function changeStep(next) {
    setStep(next);
    setCode("");
    setError("");
    setCaptcha(null);
    setCaptchaVisible(false);
    setCaptchaReload((k) => k + 1);
  }

  async function handleSubmit(e, resend = false) {
    e.preventDefault();
    if (isSubmitting) return;
    setError("");
    if (step !== "password" && !/^09[0-9]{9}$/.test(mobile)) {
      setError("شماره موبایل را ۱۱ رقمی و با ۰۹ وارد کنید.");
      return;
    }
    setIsSubmitting(true);
    try {
      const challenge = captchaVisible ? captcha : null;
      if (step === "mobile" || resend) {
        const { resend_after } = await requestMobileCode(mobile, challenge);
        setRetryAt(Date.now() + resend_after * 1000);
        changeStep("code");
        return;
      }
      if (step === "code") {
        if (!/^[0-9]{6}$/.test(code)) {
          setError("کد ۶ رقمی پیامک را وارد کنید.");
          return;
        }
        await loginWithMobile(mobile, code, challenge);
      } else {
        await login(username, password, challenge);
        if (rememberMe) localStorage.setItem(REMEMBERED_USERNAME_KEY, username);
        else localStorage.removeItem(REMEMBERED_USERNAME_KEY);
      }

      // چون این یک سیستم اطلاع‌رسانی است، همین لحظه ورود موفق از کاربر
      // اجازه ارسال اعلان می‌خواهیم — رد شدن یا عدم پشتیبانی مرورگر، به
      // روند ورود لطمه‌ای نمی‌زند (کاملاً بی‌صدا نادیده گرفته می‌شود).
      if (isPushSupported()) {
        enablePushNotifications().catch(() => {});
      }

      navigate(destination, { replace: true });
    } catch (err) {
      // اگر IP کاربر خارج از رنج‌های مجاز باشد (۴۰۳)، به‌جای هشدار معمولی
      // بالای فرم، یک Dialog جدا و پررنگ نشان می‌دهیم — چون این خطا با بقیه
      // خطاهای ورود (رمز اشتباه و...) فرق دارد و باید واضح‌تر دیده شود.
      if (err.response?.status === 403) {
        setVpnBlockedMessage(
          err.response?.data?.detail ||
            "دسترسی به پرتال فقط از شبکه مجاز امکان‌پذیر است. لطفاً اتصال VPN خود را قطع کنید.",
        );
      } else {
        setError(
          (typeof err.response?.data?.detail === "string" &&
            err.response.data.detail) ||
            "ورود با خطا مواجه شد. اطلاعات وارد‌شده را بررسی کنید.",
        );
      }
      // کپچا: نمایش از اولین پاسخی که captcha_required دارد؛ اگر نمایش داده شده، چالش مصرف‌شده عوض می‌شود
      if (err.response?.data?.captcha_required) {
        if (captchaVisible) setCaptchaReload((k) => k + 1);
        else setCaptchaVisible(true);
      } else if (captchaVisible) {
        setCaptchaReload((k) => k + 1);
      }
    } finally {
      setIsSubmitting(false);
    }
  }

  // ---------------------------------------------------------------------
  // بخش‌های JSX که جداگانه تعریف و در چیدمان اصلی استفاده می‌شوند
  // ---------------------------------------------------------------------

  // دکمه نصب PWA (در صورت امکان) و راهنمای نصب در iOS
  const installPrompt = (
    <>
      {signedOutRemotely && (
        <Alert severity="info" sx={{ mb: 2, fontSize: 13 }}>
          شما از حساب کاربری خود خارج شده اید. لطفا دوباره وارد شوید.
        </Alert>
      )}
      {androidRelease && (
        <Button
          fullWidth
          variant="outlined"
          startIcon={<GetAppOutlinedIcon />}
          href="/app"
          sx={{ mb: 2 }}
        >
          دانلود اپ اندروید FAIPCO
        </Button>
      )}
      {canInstall && !androidRelease && (
        <Button
          fullWidth
          variant="outlined"
          startIcon={<GetAppOutlinedIcon />}
          onClick={handleInstallClick}
          sx={{ mb: 2 }}
        >
          نصب اپلیکیشن روی این دستگاه
        </Button>
      )}
      {!canInstall && !androidRelease && isAndroidBrowser() && !isRunningStandalone() && (
        <Typography variant="body2" sx={{ mb: 2 }}>
          برای نصب وب‌اپ، اگر مرورگرتان گزینهٔ «نصب برنامه» یا «افزودن به صفحهٔ اصلی» دارد، آن را از منوی مرورگر انتخاب کنید.
        </Typography>
      )}
      {showIosHint && (
        <Alert severity="info" sx={{ mb: 2, fontSize: 13 }}>
          برای نصب روی آیفون: دکمه Share را بزنید و «Add to Home Screen» را
          انتخاب کنید.
        </Alert>
      )}
    </>
  );

  // نمایش حالت آفلاین به‌جای فرم، با دکمه بررسی مجدد اتصال
  const offlineState = (
    <Stack spacing={2} alignItems="center" sx={{ textAlign: "center", py: 2 }}>
      <WifiOffOutlinedIcon sx={{ fontSize: 56 }} color="error" />
      <Typography variant="subtitle1" fontWeight={700}>
        اتصال به اینترنت برقرار نیست
      </Typography>
      <Typography variant="body2" color="text.secondary">
        برای ورود به پرتال، ابتدا اتصال اینترنت خود را بررسی کنید — بعد از
        وصل‌شدن، این صفحه خودکار به‌روز می‌شود.
      </Typography>
      <Button
        variant="contained"
        startIcon={<RefreshOutlinedIcon />}
        onClick={() => recheck({ force: true })}
        disabled={isChecking}
        sx={{ mt: 1 }}
      >
        {isChecking ? "در حال بررسی..." : "تلاش مجدد"}
      </Button>
    </Stack>
  );

  // دیالوگ مسدودسازی ورود از IP غیرمجاز (مثلاً VPN) با متن تنظیم‌شده در سرور
  const vpnDialog = (
    <Dialog
      open={Boolean(vpnBlockedMessage)}
      onClose={() => setVpnBlockedMessage("")}
      maxWidth="xs"
      fullWidth
    >
      <DialogTitle>
        <Stack direction="row" spacing={1.5} alignItems="center">
          <VpnLockOutlinedIcon color="error" />
          <span>اتصال VPN شناسایی شد</span>
        </Stack>
      </DialogTitle>
      <DialogContent>
        <Typography variant="body2">{vpnBlockedMessage}</Typography>
      </DialogContent>
      <DialogActions sx={{ p: 2.5 }}>
        <Button variant="contained" onClick={() => setVpnBlockedMessage("")}>
          متوجه شدم
        </Button>
      </DialogActions>
    </Dialog>
  );

  // =========================================================================
  // فرم ورود: شناسه، رمز عبور (با نمایش/مخفی)، «مرا به خاطر بسپار»، لینک فراموشی رمز
  // =========================================================================
  const formFields = (
    <Box
      component="form"
      onSubmit={handleSubmit}
      sx={{ display: "flex", flexDirection: "column", gap: 2 }}
    >
      {step === "password" ? (
        <>
          <TextField
            label="کد پرسنلی / نام کاربری"
            value={username}
            onChange={(e) => setUsername(e.target.value)}
            required
            autoFocus
            fullWidth
            InputLabelProps={{ sx: { color: "text.primary", fontWeight: 600 } }}
            InputProps={{
              startAdornment: (
                <InputAdornment position="start">
                  <PersonOutlineIcon fontSize="small" color="action" />
                </InputAdornment>
              ),
            }}
          />
          <TextField
            label="رمز عبور"
            type={showPassword ? "text" : "password"}
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            required
            fullWidth
            InputLabelProps={{ sx: { color: "text.primary", fontWeight: 600 } }}
            InputProps={{
              startAdornment: (
                <InputAdornment position="start">
                  <LockOutlinedIcon fontSize="small" color="action" />
                </InputAdornment>
              ),
              endAdornment: (
                <InputAdornment position="end">
                  <IconButton
                    size="small"
                    edge="end"
                    onClick={() => setShowPassword((v) => !v)}
                    aria-label="نمایش رمز عبور"
                    tabIndex={-1}
                  >
                    {showPassword ? (
                      <VisibilityOffOutlinedIcon fontSize="small" />
                    ) : (
                      <VisibilityOutlinedIcon fontSize="small" />
                    )}
                  </IconButton>
                </InputAdornment>
              ),
            }}
          />
          <Stack
            direction="row"
            justifyContent="space-between"
            alignItems="center"
          >
            <FormControlLabel
              control={
                <Checkbox
                  checked={rememberMe}
                  onChange={(e) => setRememberMe(e.target.checked)}
                  size="small"
                />
              }
              label={<Typography variant="body2">مرا به خاطر بسپار</Typography>}
              sx={{ mr: 0 }}
            />
            <Link component={RouterLink} to="/forgot-password" variant="body2">
              فراموشی رمز عبور
            </Link>
          </Stack>
        </>
      ) : step === "mobile" ? (
        <TextField
          disabled={isSubmitting}
          key="mobile"
          label="شماره موبایل"
          type="tel"
          value={mobile}
          onChange={(e) => setMobile(latinDigits(e.target.value))}
          autoComplete="tel-national"
          inputProps={{ dir: "ltr", inputMode: "tel", maxLength: 16 }}
          autoFocus
          fullWidth
          required
          error={Boolean(error)}
          helperText={error || undefined}
        />
      ) : (
        <>
          <Stack direction="row" alignItems="center" spacing={1}>
            <Typography dir="ltr">{mobile}</Typography>
            <Button
              disabled={isSubmitting}
              onClick={() => changeStep("mobile")}
            >
              ویرایش شماره
            </Button>
          </Stack>
          <TextField
            key="code"
            label="کد ۶ رقمی"
            autoFocus
            fullWidth
            required
            value={code}
            onChange={(e) => setCode(latinDigits(e.target.value))}
            autoComplete="one-time-code"
            inputProps={{ dir: "ltr", inputMode: "numeric", maxLength: 6 }}
          />
        </>
      )}
      {captchaVisible && (
        <CaptchaField
          purpose="login"
          value={captcha}
          onChange={setCaptcha}
          reloadKey={captchaReload}
          disabled={isSubmitting}
        />
      )}
      {error && step !== "mobile" && <Alert severity="error">{error}</Alert>}
      <Button
        type="submit"
        variant="contained"
        size="large"
        disabled={isSubmitting}
        sx={{ mt: 1, borderRadius: 999, height: 48 }}
      >
        {isSubmitting
          ? "لطفاً صبر کنید…"
          : {
              mobile: "دریافت کد پیامکی",
              code: "تأیید و ورود",
              password: "ورود به پرتال",
            }[step]}
      </Button>
      {step === "code" && (
        <Button
          disabled={isSubmitting || secondsLeft > 0}
          onClick={(e) => handleSubmit(e, true)}
        >
          {secondsLeft
            ? `ارسال مجدد کد در ${secondsLeft.toLocaleString("fa-IR")} ثانیه`
            : "ارسال مجدد کد"}
        </Button>
      )}
      <Button
        variant="outlined"
        disabled={isSubmitting}
        sx={{ borderRadius: 999 }}
        onClick={() => changeStep(step === "password" ? "mobile" : "password")}
      >
        {step === "password"
          ? "ورود با شماره موبایل"
          : "ورود با کد پرسنلی و رمز عبور"}
      </Button>
    </Box>
  );

  // این طرح فقط حالت روشن دارد و پس‌زمینه‌اش ثابت و روشن است؛ برای این‌که رنگ متن/بوردر
  // در حالت تیره کاربر نامرئی نشود، کل صفحه در ThemeProvider همیشه‌روشن (modernLightTheme)
  // پیچیده شده تا کامپوننت‌های MUI داخلش همیشه رنگ‌بندی روشن بگیرند.
  return (
    <ThemeProvider theme={modernLightTheme}>
      <Box
        sx={{
          minHeight: "100vh",
          bgcolor: "#F3F7FA",
          // عکس پس‌زمینه صفحه ورود (قابل تنظیم در «تنظیمات سامانه» پنل Admin) مستقیماً به‌عنوان
          // CSS background-image؛ اگر عکسی تنظیم نشده باشد Backend پاسخ ۴۰۴ می‌دهد، مرورگر
          // آن را بی‌صدا نادیده می‌گیرد و همان bgcolor بالا دیده می‌شود.
          backgroundImage: `url(${LOGIN_BACKGROUND_URL})`,
          backgroundSize: "cover",
          backgroundPosition: "center",
          backgroundRepeat: "no-repeat",
          // فونت وزیرمتن به‌صورت صریح (مستقل از تنظیمات تم) برای کل صفحه
          fontFamily: "'Vazirmatn', 'Tahoma', sans-serif",
          position: "relative",
          // چیدمان "block" ساده (نه Flex): در موبایل کارت (تنها فرزند، بدون position:absolute)
          // بدون هیچ فاصله‌ای از بالای صفحه شروع می‌شود؛ در دسکتاپ کارت موقعیت مطلق دارد.
          display: "block",
          p: 0,
        }}
      >
        <Paper
          elevation={0}
          sx={{
            width: "100%",
            maxWidth: { xs: "100%", md: 780 },
            minHeight: { xs: "100vh", md: 575 },
            display: "flex",
            flexDirection: { xs: "column", md: "row" },
            borderRadius: { xs: 0, md: 4 },
            // دسکتاپ: کارت با موقعیت مطلق، ۲۰۰px فاصله از سمت راست صفحه و وسط ارتفاع صفحه.
            // "left" نوشته شده چون stylis-plugin-rtl مقادیر left/right را خودکار قرینه می‌کند
            // و "left: 200px" در خروجی نهایی به "right: 200px" تبدیل می‌شود.
            position: { md: "absolute" },
            top: { md: "50%" },
            left: { md: "200px" },
            transform: { md: "translateY(-50%)" },
            boxShadow: { xs: "none", md: "0 24px 55px rgba(33,67,91,.13)" },
            overflow: "hidden",
          }}
        >
          {/* پنل فرم ورود — همیشه اول در DOM، یعنی در دسکتاپ سمت راست (طبق RTL) */}
          <Box
            sx={{
              flex: 1,
              display: "flex",
              flexDirection: "column",
              // موبایل: محتوا (هدر برند + فرم) از بالا شروع می‌شود، چون این باکس کل ارتفاع صفحه
              // (100vh) را پر می‌کند؛ دسکتاپ: کارت ارتفاع محدود دارد و محتوا عمودی وسط‌چین است.
              justifyContent: { xs: "flex-start", md: "center" },
              bgcolor: "#fff",
              p: { xs: 0, md: 4.5 },
            }}
          >
            {/* هدر برند — فقط موبایل (در دسکتاپ پنل معرفی کنارش برند را نشان می‌دهد) */}
            <Box
              sx={{
                display: { xs: "flex", md: "none" },
                alignItems: "center",
                gap: 1.5,
                background:
                  cfg.background || "linear-gradient(110deg, #3476ad, #2b91a5)",
                color: "#fff",
                // فاصله ناحیه امن بالا: هدر در موبایل به بالای صفحه چسبیده و با viewport-fit=cover
                // نباید زیر Dynamic Island / ناچ برود (این صفحه خارج از Layout اصلی رندر می‌شود).
                pt: "env(safe-area-inset-top, 0px)",
                px: 2.5,
                py: 2.25,
                mb: 3.5,
              }}
            >
              <BrandLogo surface="login" alt={headerTitle} />
              <Box sx={{ minWidth: 0 }}>
                {cfg.show_title && (
                  <Typography noWrap sx={surfaceTitleSx(cfg, "title")}>
                    {headerTitle}
                  </Typography>
                )}
                {cfg.show_subtitle && (
                  <Typography noWrap sx={surfaceTitleSx(cfg, "subtitle")}>
                    {headerSubtitle}
                  </Typography>
                )}
              </Box>
            </Box>

            {/* عنوان، فرم ورود (یا حالت آفلاین) و شماره نسخه */}
            <Box
              sx={{
                px: { xs: 2.5, md: 0 },
                pb: { xs: 4, md: 0 },
                maxWidth: 430,
                mx: { xs: "auto", md: 0 },
                width: "100%",
              }}
            >
              <Typography variant="h4" fontWeight={800} sx={{ mb: 1 }}>
                {step === "code" ? "تأیید شماره موبایل" : "ورود به حساب کاربری"}
              </Typography>
              <Typography
                variant="body2"
                fontWeight={600}
                color="text.primary"
                sx={{ mb: 3, lineHeight: 1.9 }}
              >
                {
                  {
                    mobile:
                      "شماره موبایل ثبت‌شده در پرونده پرسنلی خود را وارد کنید.",
                    code: "اگر این شماره در سامانه ثبت شده باشد، کد ورود برایتان پیامک می‌شود. اگر پیامکی دریافت نکردید، شماره را بررسی کنید یا با کد پرسنلی و رمز عبور وارد شوید.",
                    password:
                      "برای دسترسی به داشبورد، کد پرسنلی و رمز عبور خود را وارد کنید.",
                  }[step]
                }
              </Typography>

              {isOnline ? (
                <>
                  {installPrompt}
                  {formFields}
                </>
              ) : (
                offlineState
              )}

              {appVersion && (
                <Typography
                  variant="caption"
                  color="text.secondary"
                  sx={{
                    display: "block",
                    textAlign: "center",
                    mt: 3,
                    opacity: 0.6,
                    direction: "ltr",
                  }}
                >
                  {appVersion}
                </Typography>
              )}
            </Box>
          </Box>

          {/* پنل معرفی — فقط دسکتاپ، در سمت چپ (دومین فرزند، طبق RTL) */}
          <Box
            sx={{
              display: { xs: "none", md: "flex" },
              flex: 1,
              flexDirection: "column",
              justifyContent: "center",
              gap: 3.5,
              color: "#fff",
              p: 4.5,
              position: "relative",
              overflow: "hidden",
              // دو لایه پس‌زمینه: نقطه‌های شعاعی ریز (بافت) روی گرادیانت پنل (طبق تنظیمات برندینگ)
              background:
                "radial-gradient(circle at 18% 15%, rgba(255,255,255,.10) 0 1px, transparent 1.5px), " +
                desktopPanelBackground(cfg.background),
              backgroundSize: "18px 18px, 100% 100%",
            }}
          >
            {/* لوگو و عنوان برند */}
            <Stack direction="row" spacing={1.5} alignItems="center">
              <BrandLogo surface="login" alt={headerTitle} />
              <Box>
                {cfg.show_title && (
                  <Typography sx={surfaceTitleSx(cfg, "title")}>
                    {headerTitle}
                  </Typography>
                )}
                {cfg.show_subtitle && (
                  <Typography
                    sx={{ mt: 0.25, ...surfaceTitleSx(cfg, "subtitle") }}
                  >
                    {headerSubtitle}
                  </Typography>
                )}
              </Box>
            </Stack>

            {/* متن معرفی و فهرست خدمات */}
            <Box>
              <Typography
                variant="h5"
                fontWeight={800}
                sx={{ mb: 2, lineHeight: 1.8 }}
              >
                همه خدمات پرسنلی،
                <br />
                در یک نگاه
              </Typography>
              <Typography
                variant="body2"
                sx={{ opacity: 0.9, lineHeight: 2.1, mb: 3 }}
              >
                با وارد شدن به پرتال، تردد، مرخصی، فیش حقوقی و اطلاعیه‌های
                سازمانی همیشه در دسترس شماست.
              </Typography>
              <Stack spacing={1.5}>
                {PROMO_FEATURES.map((f) => (
                  <Stack
                    key={f.label}
                    direction="row"
                    spacing={1.5}
                    alignItems="center"
                    sx={{
                      minHeight: 47,
                      px: 2,
                      borderRadius: 999,
                      bgcolor: "rgba(255,255,255,0.09)",
                      border: "1px solid rgba(255,255,255,0.07)",
                    }}
                  >
                    {f.icon}
                    <Typography fontSize={13} fontWeight={700}>
                      {f.label}
                    </Typography>
                  </Stack>
                ))}
              </Stack>
            </Box>
          </Box>
        </Paper>

        {/* دیالوگ مسدودسازی IP */}
        {vpnDialog}
      </Box>
    </ThemeProvider>
  );
}
