import { useEffect, useRef, useState } from "react";
import {
  Alert,
  Box,
  Button,
  LinearProgress,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  Divider,
  Stack,
  TextField,
  Typography,
} from "@mui/material";
import { fetchPasswordOtpOptions, sendEmailChangeOtp, sendMobileOtp, updateMyContactInfo } from "../api/auth";
import { normalizeSearchText } from "../utils/searchText";
import { useAuth } from "../context/AuthContext";
import OtpCodeField from "./OtpCodeField";

const GENDER_LABELS = { 1: "مرد", 2: "زن" };

// مشخصات فقط‌خواندنی: [کلید در /auth/me، برچسب، قالب‌بندی اختیاری]
const READONLY_FIELDS = [
  ["full_name", "نام و نام خانوادگی"],
  ["hire_date_jalali", "تاریخ استخدام"],
  ["position_title", "سمت"],
  ["department_name", "واحد"],
  ["education_title", "مدرک تحصیلی"],
  ["birth_date_jalali", "تاریخ تولد"],
  ["national_code", "کد ملی"],
  ["gender", "جنسیت", (v) => GENDER_LABELS[v] || "—"],
  ["address", "آدرس"],
];

const digits = value => normalizeSearchText(value).replace(/\D/g, "");
const validPhone = value => /^0\d{10}$/.test(value);
const message = (err, fallback) => typeof err.response?.data?.detail === "string"
  ? err.response.data.detail : fallback;

export default function EditContactInfoDialog({ open, onClose }) {
  const { user, refetchUser } = useAuth();
  if (!open || !user) return null;
  return <ContactDialog key={user.id} user={user} refresh={refetchUser} onClose={onClose} />;
}

function ContactDialog({ user, refresh, onClose }) {
  const [field, setField] = useState(null);
  const [value, setValue] = useState("");
  const [code, setCode] = useState("");
  const [password, setPassword] = useState("");
  const [delivery, setDelivery] = useState(null);
  const [sms, setSms] = useState(null);
  const [attempt, setAttempt] = useState(0);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState(null);
  const [busy, setBusy] = useState(false);
  const [resending, setResending] = useState(false);
  const pending = useRef(false);
  const [wait, setWait] = useState(0);
  const email = field === "email";
  const label = email ? "ایمیل" : "شماره موبایل";
  const next = email ? value.trim() : digits(value);
  const current = user[field] || "";
  const changed = email ? next.toLowerCase() !== current.trim().toLowerCase() : next !== digits(current);
  const valid = email ? /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(next) && next.length <= 255 : validPhone(next);
  const hasPhone = validPhone(digits(user.mobile));
  const noPhone = email && !hasPhone;
  const passwordMode = !email && sms === false;
  const blocked = !user.employee_id || noPhone || (email && sms === false);
  const working = busy || resending;
  const confirming = Boolean(delivery);
  const title = field ? (current ? "ویرایش " : "افزودن ") + label : "مشخصات کاربری";
  const canSubmit = !working && !blocked && typeof sms === "boolean" && changed && valid &&
    (passwordMode ? Boolean(password) : confirming ? code.length === 6 : wait === 0);

  useEffect(() => {
    if (!field || !user.employee_id || noPhone) return;
    let active = true;
    fetchPasswordOtpOptions().then(data => {
      if (typeof data.sms_enabled !== "boolean") throw Error("Missing SMS status");
      if (active) setSms(data.sms_enabled);
    }).catch(() => { if (active) setSms("error"); });
    return () => { active = false; };
  }, [field, attempt, user.employee_id, noPhone]);

  useEffect(() => {
    if (!wait) return;
    const timer = setTimeout(() => setWait(n => Math.max(0, n - 1)), 1000);
    return () => clearTimeout(timer);
  }, [wait]);

  function edit(name) {
    setField(name);
    setValue(name === "email" ? user.email || "" : "");
    setError("");
    setNotice(null);
    setCode("");
    setPassword("");
    setDelivery(null);
    setSms(null);
    setWait(0);
  }

  function back() {
    if (working) return;
    if (!confirming) return edit(null);
    setDelivery(null);
    setCode("");
    setError("");
  }

  async function send() {
    const receipt = await (email ? sendEmailChangeOtp(next) : sendMobileOtp(next));
    setCode("");
    setError("");
    return receipt;
  }

  async function submit(event) {
    event.preventDefault();
    if (!canSubmit || pending.current) return;
    pending.current = true;
    setBusy(true);
    setError("");
    try {
      if (!confirming && !passwordMode) {
        setDelivery(await send());
        return;
      }
      await updateMyContactInfo(email
        ? { email: next, emailOtpCode: code }
        : { mobile: next, ...(passwordMode ? { currentPassword: password } : { mobileOtpCode: code }) });
      edit(null);
      let fresh;
      try { fresh = await refresh(); } catch { /* The write already succeeded. */ }
      setNotice(fresh ? { severity: "success", text: label + " با موفقیت ذخیره شد." }
        : { severity: "warning", text: label + " ذخیره شد. برای دیدن مقدار جدید صفحه را تازه کنید." });
    } catch (err) {
      const retry = Number(err.response?.headers?.["retry-after"]);
      if (retry > 0) setWait(retry);
      setError(message(err, "درخواست انجام نشد. دوباره تلاش کنید."));
    } finally {
      pending.current = false;
      setBusy(false);
    }
  }

  return (
    <Dialog open onClose={working ? undefined : onClose} fullWidth maxWidth="xs"
      aria-labelledby="contact-title">
      <DialogTitle id="contact-title">{title}</DialogTitle>
      <DialogContent dividers>
        {!field ? (
          <Stack spacing={2}>
            {notice && <Alert severity={notice.severity}>{notice.text}</Alert>}
            {["mobile", "email"].map(name => {
              const caption = name === "email" ? "ایمیل" : "شماره موبایل";
              return (
                <Stack key={name} direction="row" alignItems="center" spacing={1}>
                  <Box sx={{ flex: 1, minWidth: 0 }}>
                    <Typography color="text.secondary" variant="body2">{caption}</Typography>
                    <Typography sx={{ overflowWrap: "anywhere" }}>
                      {user[name] ? <bdi dir="ltr">{user[name]}</bdi> : "ثبت نشده"}
                    </Typography>
                  </Box>
                  {user.employee_id && <Button variant="outlined" disabled={working}
                    aria-label={(user[name] ? "ویرایش " : "افزودن ") + caption}
                    onClick={() => edit(name)}>{user[name] ? "ویرایش" : "افزودن"}</Button>}
                </Stack>
              );
            })}
            {!user.employee_id && <Alert severity="info">این حساب به پروندهٔ پرسنلی متصل نیست و امکان تأیید پیامکی ندارد.</Alert>}
            {user.employee_id && <>
              <Divider>مشخصات پرسنلی</Divider>
              <Stack spacing={1.5}>
                {READONLY_FIELDS.map(([key, caption, format]) => (
                  <Stack key={key} direction="row" justifyContent="space-between" spacing={2}>
                    <Typography variant="body2" color="text.secondary" sx={{ flexShrink: 0 }}>{caption}</Typography>
                    <Typography variant="body2" sx={{ overflowWrap: "anywhere" }}>
                      <bdi>{key === "full_name" ? [user.first_name, user.last_name].filter(Boolean).join(" ") || "—"
                        : format ? format(user[key]) : user[key] || "—"}</bdi>
                    </Typography>
                  </Stack>
                ))}
              </Stack>
              <Typography variant="caption" color="text.secondary">
                برای اصلاح مشخصات پرسنلی به واحد منابع انسانی مراجعه کنید.
              </Typography>
            </>}
          </Stack>
        ) : (
          <Stack component="form" id="contact-form" noValidate onSubmit={submit} spacing={2}>
            {noPhone ? (
              <Alert severity="info" action={<Button color="inherit" onClick={() => edit("mobile")}>ثبت موبایل</Button>}>
                ابتدا شماره موبایل خود را ثبت و تأیید کنید.
              </Alert>
            ) : sms === "error" ? (
              <Alert severity="error" action={<Button color="inherit" onClick={() => {
                setSms(null); setAttempt(n => n + 1);
              }}>تلاش دوباره</Button>}>دریافت وضعیت پیامک ناموفق بود.</Alert>
            ) : sms === null ? <LinearProgress aria-label="بررسی وضعیت پیامک" />
              : blocked ? <Alert severity="warning">ثبت ایمیل به تأیید پیامکی نیاز دارد. سرویس پیامک اکنون فعال نیست.</Alert>
              : confirming ? <>
                <Typography variant="body2">{label} جدید</Typography>
                <Typography sx={{ overflowWrap: "anywhere" }}><bdi dir="ltr">{next}</bdi></Typography>
                <OtpCodeField value={code} onChange={v => { setCode(v); setError(""); }}
                  resetKey={next} initialDelivery={delivery} onSend={send}
                  onSendingChange={setResending} disabled={busy} />
              </> : <>
                {current && <Typography variant="body2" color="text.secondary">
                  {label} فعلی‌ شما <bdi dir="ltr">{current}</bdi>
                </Typography>}
                <TextField autoFocus required fullWidth type={email ? "email" : "tel"}
                  label={label + " جدید"} autoComplete={email ? "email" : "tel"}
                  inputProps={{ dir: "ltr", inputMode: email ? "email" : "tel" }}
                  placeholder={email ? "name@example.com" : "09123456789"}
                  value={value} disabled={busy}
                  onChange={e => { setValue(email ? e.target.value : digits(e.target.value)); setError(""); }}
                  error={Boolean(value && changed && !valid)}
                  helperText={value && changed && !valid ? (email ? "آدرس ایمیل معتبر وارد کنید." : "شماره باید ۱۱ رقم باشد و با صفر شروع شود.") : undefined} />
                {passwordMode ? <TextField required fullWidth
                  type="password" autoComplete="current-password" disabled={busy}
                  label={user.has_custom_password ? "رمز عبور فعلی" : "کد ملی"}
                  value={password} onChange={e => setPassword(e.target.value)} />
                  : <Typography variant="body2" color="text.secondary">
                    {email ? <>کد تأیید به موبایل ثبت‌شدهٔ شما <bdi dir="ltr">{digits(user.mobile).slice(0,4)}***{digits(user.mobile).slice(-4)}</bdi> پیامک می‌شود.</>
                      : "کد تأیید فقط به شمارهٔ جدید پیامک می‌شود."}
                  </Typography>}
              </>}
            {error && <Alert severity="error">{error}</Alert>}
          </Stack>
        )}
      </DialogContent>
      <DialogActions sx={{ flexWrap: "wrap", gap: 1 }}>
        {!field ? <Button disabled={working} onClick={onClose}>بستن</Button> : <>
          <Button disabled={working} onClick={back}>{confirming ? "اصلاح " + label : "بازگشت"}</Button>
          {!blocked && typeof sms === "boolean" && <Button type="submit" form="contact-form"
            variant="contained" disabled={!canSubmit}>
            {busy ? "در حال انجام…" : confirming || passwordMode ? "تأیید و ذخیره" : wait ? `ارسال دوباره (${wait})` : "ارسال کد تأیید"}
          </Button>}
        </>}
      </DialogActions>
    </Dialog>
  );
}
