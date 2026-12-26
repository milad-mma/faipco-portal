// صف تلاش دوباره‌ی ارسال‌های ناموفق بکاپ (GET /backup/retry-queue). اگر صف خالی باشد چیزی نشان نمی‌دهد.
// هر ردیف: فایل بکاپ، مقصدهای منتظر با تعداد تلاش، زمان تلاش بعدی و آخرین خطا؛ دکمه‌های «تلاش دوباره الان» و «حذف از صف».
import { useCallback, useEffect, useRef, useState } from "react";
import { Alert, Box, Button, CircularProgress, Stack, Typography } from "@mui/material";
import ReplayOutlinedIcon from "@mui/icons-material/ReplayOutlined";
import { discardRetryItem, fetchRetryQueue, runRetryQueueNow } from "../api/backup";
import { toPersianDigits } from "../utils/searchText";

export default function BackupRetryQueue({ refreshKey, onChanged }) {
  const [queue, setQueue] = useState(null);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState(null); // { success, message }

  const sequence = useRef(0);
  const timer = useRef(null);
  const [state, setState] = useState("loading");
  const load = useCallback(async () => {
    const request = ++sequence.current;
    setState("loading");
    try {
      const data = await fetchRetryQueue();
      if (request !== sequence.current) return;
      if (!Array.isArray(data?.items)) throw new Error();
      setQueue(data);
      setState("ready");
    } catch (error) {
      if (request !== sequence.current) return;
      setQueue(null);
      setState(error.response?.status === 403 ? "denied" : "error");
    }
  }, []);

  useEffect(() => {
    load();
    return () => { sequence.current += 1; };
  }, [load, refreshKey]);
  useEffect(() => () => clearTimeout(timer.current), []);

  async function handleRunNow() {
    setBusy(true);
    setMessage(null);
    try {
      const data = await runRetryQueueNow();
      setMessage({ success: true, message: data.message });
      // نتیجه در پس‌زمینه آماده می‌شود؛ چند ثانیه بعد دوباره خوانده می‌شود
      clearTimeout(timer.current);
      timer.current = setTimeout(() => {
        load();
        onChanged?.();
      }, 8000);
    } catch (err) {
      setMessage({ success: false, message: err.response?.data?.detail || "تلاش دوباره شروع نشد." });
    } finally {
      setBusy(false);
    }
  }

  async function handleDiscard(item) {
    const names = item.destinations.map((d) => d.label).join("، ");
    if (!window.confirm([
      "این فایل از صف و دیسک سرور برای همیشه حذف می‌شود.",
      item.filename,
      "ارسال مجدد به این مقصدها متوقف می‌شود", names,
      "این کار قابل بازگشت نیست. حذف شود؟",
    ].join("\n"))) return;
    setBusy(true);
    setMessage(null);
    try {
      await discardRetryItem(item.filename, item.version);
      setMessage({ success: true, message: "فایل از صف حذف شد." });
    } catch (err) {
      setMessage({ success: false, message: err.response?.data?.detail || "حذف از صف ناموفق بود." });
    } finally {
      await load();
      setBusy(false);
    }
  }

  if (state === "loading") return <CircularProgress size={18} aria-label="دریافت صف بکاپ" />;
  if (state === "denied") return <Alert severity="warning">دسترسی به صف بکاپ مجاز نیست.</Alert>;
  if (state === "error") return (
    <Alert severity="error" action={<Button color="inherit" onClick={load}>تلاش دوباره</Button>}>
      وضعیت صف بکاپ مشخص نیست. دریافت فهرست ناموفق بود.
    </Alert>
  );
  if (!queue?.items?.length) return message ? <Alert severity={message.success ? "success" : "error"}>{message.message}</Alert> : null;

  return (
    <Alert severity="warning" icon={<ReplayOutlinedIcon />}>
      <Typography variant="body2" fontWeight={700} sx={{ mb: 1 }}>
        ارسال‌های منتظر تلاش دوباره
      </Typography>
      <Typography variant="caption" color="text.secondary" component="div" sx={{ mb: 1.5 }}>
        این فایل‌ها به بعضی مقصدها نرسیدند و خودکار دوباره فرستاده می‌شوند (حداکثر {toPersianDigits(queue.max_attempts)} تلاش با
        فاصله‌ی بیشتر).
      </Typography>
      <Stack spacing={1.5}>
        {queue.items.map((item) => (
          <Box key={item.filename}>
            <Typography variant="body2" sx={{ direction: "ltr", textAlign: "right" }}>
              {item.filename}
            </Typography>
            {item.destinations.map((d) => (
              <Typography key={d.kind} variant="caption" component="div" color="text.secondary">
                {d.label}: تلاش {toPersianDigits(d.attempts)} — بعدی {new Date(d.next_at).toLocaleString("fa-IR")}
                {d.last_error ? ` — خطا: ${d.last_error}` : ""}
              </Typography>
            ))}
            <Button size="small" color="inherit" disabled={busy || !item.version} onClick={() => handleDiscard(item)} sx={{ mt: 0.5 }}>
              حذف از صف
            </Button>
          </Box>
        ))}
      </Stack>
      {message && (
        <Alert severity={message.success ? "success" : "error"} sx={{ mt: 1.5 }}>
          {message.message}
        </Alert>
      )}
      <Button
        variant="outlined"
        color="inherit"
        onClick={handleRunNow}
        disabled={busy}
        startIcon={busy ? <CircularProgress size={14} /> : <ReplayOutlinedIcon />}
        sx={{ mt: 1.5, height: 40 }}
      >
        تلاش دوباره همین الان
      </Button>
    </Alert>
  );
}
