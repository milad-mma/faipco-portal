// صف تلاش دوباره‌ی ارسال‌های ناموفق بکاپ (GET /backup/retry-queue). اگر صف خالی باشد چیزی نشان نمی‌دهد.
// هر ردیف: فایل بکاپ، مقصدهای منتظر با تعداد تلاش، زمان تلاش بعدی و آخرین خطا؛ دکمه‌های «تلاش دوباره الان» و «حذف از صف».
import { useCallback, useEffect, useRef, useState } from "react";
import { Alert, Box, Button, CircularProgress, Stack, Typography } from "@mui/material";
import NoteDialog from "./NoteDialog";
import ReplayOutlinedIcon from "@mui/icons-material/ReplayOutlined";
import { discardRetryItem, fetchRetryQueue, runRetryQueueNow } from "../api/backup";
import { toPersianDigits } from "../utils/searchText";

export default function BackupRetryQueue({ refreshKey, onChanged }) {
  const [queue, setQueue] = useState(null);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState(null); // { success, message }

  const sequence = useRef(0);
  const timer = useRef(null);
  const [selected, setSelected] = useState(null);
  const [checking, setChecking] = useState(false);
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
      return data;
    } catch (error) {
      if (request !== sequence.current) return;
      if (error.response?.status === 403 || error.response?.status === 401) {
        setQueue(null);
        setSelected(null);
      }
      setState(error.response?.status === 403 ? "denied" : "error");
    }
  }, []);

  useEffect(() => {
    load();
    return () => { sequence.current += 1; };
  }, [load, refreshKey]);
  useEffect(() => () => clearTimeout(timer.current), []);

  async function handleRunNow() {
    setChecking(true);
    setMessage({ info: true, message: "در حال بررسی نتیجهٔ ارسال…" });
    const previous = new Map(queue.items.map(item => [item.filename, item.version]));
    const request = sequence.current;
    try {
      await runRetryQueueNow();
      if (request !== sequence.current) {
        setChecking(false);
        return;
      }
      // A 202 acknowledges scheduling only. Wait for every original row to change.
      async function check(round) {
        const data = await load();
        const unchanged = data?.items.some(item => previous.has(item.filename)
          && previous.get(item.filename) === item.version);
        if (unchanged && round < 15) {
          timer.current = setTimeout(() => check(round + 1), 3000);
          return;
        }
        setChecking(false);
        if (!data || unchanged) {
          setMessage({ info: true, message: "نتیجهٔ نهایی مشخص نیست. وضعیت صف را دوباره بررسی کنید." });
        } else if (data.items.length) {
          setMessage({ message: "ارسال کامل نشد. خطای هر مقصد را در فهرست ببینید." });
        } else {
          setMessage({ info: true, message: "صف خالی است. وضعیت بکاپ را در «آخرین اجرا» بررسی کنید." });
        }
        if (data) onChanged?.();
      }
      timer.current = setTimeout(() => check(1), 2000);
    } catch (err) {
      setChecking(false);
      setMessage({ message: err.response?.data?.detail || "تلاش دوباره شروع نشد." });
    }
  }

  async function handleDiscard() {
    const item = selected;
    if (!item || busy || checking) return;
    setBusy(true);
    setMessage(null);
    try {
      await discardRetryItem(item.filename, item.version);
      setMessage({ success: true, message: "فایل از صف حذف شد." });
    } catch (err) {
      setMessage({ success: false, message: err.response?.data?.detail || "حذف از صف ناموفق بود." });
    } finally {
      setSelected(null);
      await load();
      setBusy(false);
    }
  }

  if (!queue?.items?.length && state === "loading") return <CircularProgress size={18} aria-label="دریافت صف بکاپ" />;
  if (state === "denied") return <Alert severity="warning">دسترسی به صف بکاپ مجاز نیست.</Alert>;
  if (!queue?.items?.length && state === "error") return (
    <Alert severity="error" action={<Button color="inherit" onClick={load}>تلاش دوباره</Button>}>
      وضعیت صف بکاپ مشخص نیست. دریافت فهرست ناموفق بود.
    </Alert>
  );
  if (!queue?.items?.length) return message ? <Alert severity={message.info ? "info" : message.success ? "success" : "error"}>{message.message}</Alert> : null;

  return (
    <Alert severity="warning" icon={<ReplayOutlinedIcon />}>
      <Typography variant="body2" fontWeight={700} sx={{ mb: 1 }}>
        ارسال‌های منتظر تلاش دوباره
      </Typography>
      <Typography variant="caption" color="text.secondary" component="div" sx={{ mb: 1.5 }}>
        پس از {toPersianDigits(queue.max_attempts)} تلاش مجدد ناموفق، ارسال خودکار متوقف می‌شود.
        بعد از برقراری دسترسی می‌توانید دوباره تلاش کنید.
      </Typography>
      {state === "error" && (
        <Alert severity="error" action={<Button color="inherit" onClick={load}>به‌روزرسانی</Button>}>
          دریافت صف ناموفق بود. آخرین اطلاعات موجود نمایش داده می‌شود.
        </Alert>
      )}
      <Stack spacing={1.5}>
        {queue.items.map((item) => (
          <Box key={item.filename}>
            <Typography variant="body2" sx={{ direction: "ltr", textAlign: "right" }}>
              {item.filename}
            </Typography>
            {item.destinations.map((d) => (
              <Typography key={d.kind} variant="caption" component="div" color="text.secondary">
                {d.label}: تلاش {toPersianDigits(d.attempts)}{" — "}
                {d.paused ? "تلاش خودکار متوقف شده است" : "بعدی " + new Date(d.next_at).toLocaleString("fa-IR")}
                {d.last_error ? ` — خطا: ${d.last_error}` : ""}
              </Typography>
            ))}
            <Button size="small" color="inherit" disabled={busy || checking || state !== "ready" || !item.version} onClick={() => setSelected(item)} sx={{ mt: 0.5 }}>
              حذف از صف
            </Button>
          </Box>
        ))}
      </Stack>
      {message && (
        <Alert severity={message.info ? "info" : message.success ? "success" : "error"} sx={{ mt: 1.5 }}>
          {message.message}
        </Alert>
      )}
      <Button
        variant="outlined"
        color="inherit"
        onClick={handleRunNow}
        disabled={busy || checking || state !== "ready"}
        startIcon={checking ? <CircularProgress size={14} /> : <ReplayOutlinedIcon />}
        sx={{ mt: 1.5, height: 40 }}
      >
        تلاش دوباره همین الان
      </Button>
      <NoteDialog
        open={Boolean(selected)}
        hideNote
        title="حذف فایل از صف بکاپ"
        confirmLabel="حذف قطعی فایل"
        warning={selected && (
          <Box sx={{ overflowWrap: "anywhere" }}>
            <Typography component="div" dir="ltr" variant="body2">{selected.filename}</Typography>
            <Box sx={{ my: 1 }}>مقصدها: {selected.destinations.map(d => d.label).join("، ")}</Box>
            این فایل از صف و دیسک سرور حذف می‌شود و ارسال مجدد آن متوقف خواهد شد. این کار قابل بازگشت نیست.
          </Box>
        )}
        onClose={() => setSelected(null)}
        onConfirm={handleDiscard}
      />
    </Alert>
  );
}
