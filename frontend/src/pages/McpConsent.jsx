import {useState} from "react";
import {Alert, Button, Stack, Typography} from "@mui/material";
import {apiClient} from "../api/client";
import {useAuth} from "../context/AuthContext";

export default function McpConsent() {
  const {user} = useAuth();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function approve() {
    setBusy(true);
    setError("");
    try {
      const {data} = await apiClient.post("/mcp/oauth/approve", Object.fromEntries(new URLSearchParams(location.search)));
      window.location.replace(data.redirect);
    } catch {
      setError("اتصال تأیید نشد. مجوز گزارش‌های حساب و تنظیمات اتصال را بررسی کنید.");
      setBusy(false);
    }
  }
  return <Stack dir="rtl" spacing={2} sx={{maxWidth:500,mx:"auto",p:3}}>
    <Typography variant="h5">اتصال گزارش‌های پرتال به ChatGPT</Typography>
    <Typography>با تأیید شما، ChatGPT می‌تواند برای یک ساعت در حدود مجوزهای حساب شما، آمار خطاها، تحویل اعلان‌ها، مصرف سرور و تعداد درخواست‌های وام و مساعده در سایت‌های مجاز را بخواند.</Typography>
    {user?.is_superuser && <Typography>با حساب مدیر کل، دستیار همچنین به رکوردهای عملیاتی همه سایت‌ها، نام و کد پرسنلی، صف وام، زمان رخدادها و محل خطا در کد دسترسی خواندنی دارد.</Typography>}
    {error && <Alert severity="error">{error}</Alert>}
    {user ? <Button variant="contained" disabled={busy} onClick={approve}>تأیید دسترسی فقط‌خواندنی</Button>
      : <><Typography>در یک تب دیگر وارد پرتال شوید و سپس این صفحه را تازه کنید.</Typography><Button href="/login" target="_blank" rel="noopener noreferrer">ورود به پرتال</Button></>}
    <Button href="/my-dashboard">انصراف</Button>
  </Stack>;
}
