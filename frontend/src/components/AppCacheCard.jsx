import { useState } from "react";
import { Alert, Button, CircularProgress, Typography } from "@mui/material";
import CachedOutlinedIcon from "@mui/icons-material/CachedOutlined";
import { bustAppCache } from "../api/system";

export default function AppCacheCard() {
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState(null); // { success, message } | null

  async function handleClick() {
    setResult(null);
    setBusy(true);
    try {
      const data = await bustAppCache(true);
      setResult({ success: true, realtimeSent: data.realtime_sent !== false, message: data.message });
    } catch (err) {
      setResult({ success: false, message: err.response?.data?.detail || "درخواست تازه‌سازی پرتال انجام نشد. دوباره تلاش کنید." });
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <Typography variant="subtitle1" fontWeight={700} sx={{ mb: 1 }}>
        تازه‌سازی برنامه برای کاربران
      </Typography>
      <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
        پس از انتشار نسخه جدید، تب‌های باز به‌صورت خودکار تازه می‌شوند.
        فقط برای تکرار تازه‌سازی بدون انتشار نسخه جدید از این دکمه استفاده کنید.
        تب‌های متوقف‌شده هنگام بازگشت و صفحه‌های در حال ویرایش پس از خروج از فرم بررسی می‌شوند.
      </Typography>
      {result && (
        <Alert severity={result.success ? (result.realtimeSent ? "success" : "warning") : "error"} sx={{ mb: 2 }}>
          {result.message}
        </Alert>
      )}
      <Button
        variant="outlined"
        startIcon={busy ? <CircularProgress size={18} /> : <CachedOutlinedIcon />}
        onClick={() => handleClick()}
        disabled={busy}
      >
        {busy ? "در حال ثبت درخواست..." : "تازه‌سازی خودکار یک‌باره"}
      </Button>
    </>
  );
}
