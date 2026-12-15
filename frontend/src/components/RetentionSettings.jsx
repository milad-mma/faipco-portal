import { useState } from "react";
import { Alert, Box, Button, Chip, Collapse, Divider, Paper, Stack, TextField, Typography } from "@mui/material";
import ScheduleOutlined from "@mui/icons-material/ScheduleOutlined";
import { apiClient } from "../api/client";
import { useAuth } from "../context/AuthContext";

const labels = {
  dispatch: ["تاریخچه ارسال و جزئیات تحویل", "از پایان ارسال یا آخرین پذیرش، رسید یا کلیک، هر کدام دیرتر باشد"],
  portal: ["آنلاین در پرتال", "از پایان اتصال"],
  work: ["آنلاین در محیط کار", "از پایان اتصال یا شیفت، هر کدام دیرتر باشد"],
  android: ["صندوق اعلان اندروید", "از انقضای پیام"],
  errors: ["رخدادهای خطا", "از وقوع خطا"],
  sync: ["همگام‌سازی موفق", "از پایان اجرای بدون هشدار"],
  issues: ["همگام‌سازی ناموفق یا دارای هشدار", "از پایان اجرای دارای خطا، هشدار یا نتیجهٔ ناقص"],
};
const notes = {
  tracking: "متن، گیرندگان و جزئیات تحویل صف عمومی با هم پاک می‌شوند. کلید فنی برای جلوگیری از ارسال تکراری باقی می‌ماند. ارسال فعال، تلاش مجدد، صف مستقل اتوماسیون و سابقه خواندن اطلاعیه‌ها محفوظ‌اند. تنظیم صندوق اندروید با صفحه اپ اندروید مشترک است.",
  presence: "سوابق GPS و تردد رسمی حذف نمی‌شوند. اتصال باز و شیفت ناتمام حفظ می‌شوند.",
  sync: "آخرین اجرای موفق هر سایت و اجراهای ناتمام حفظ می‌شوند.",
  android: "مدت اعتبار و روش تحویل اعلان تغییر نمی‌کند.",
  errors: "گروه خطا پس از گذشت همین مدت از آخرین وقوع، در صورت نداشتن رخداد باقی‌مانده حذف می‌شود.",
};
const format = new Intl.DateTimeFormat("fa-IR-u-ca-persian", {
  timeZone: "Asia/Tehran", year: "numeric", month: "2-digit", day: "2-digit",
  hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23",
});
const date = (v) => v ? format.format(new Date(v)) : "رکوردی وجود ندارد";
const fa = (v) => Number(v).toLocaleString("fa-IR");
const validDays = (v) => Number.isInteger(+v) && +v >= 1 && +v <= 3650;
const digits = (s) => s.replace(/[۰-۹٠-٩]/g, c => String(c.charCodeAt(0) % 16));

export default function RetentionSettings({ module, onSaved }) {
  const { user } = useAuth();
  const [open, setOpen] = useState(false);
  const [rows, setRows] = useState(null);
  const [draft, setDraft] = useState({});
  const [busy, setBusy] = useState(false);
  const [review, setReview] = useState(false);
  const [message, setMessage] = useState(null);
  if (!user?.is_superuser) return null;
  const path = "/retention/" + module;
  async function request(action) {
    setBusy(true);
    setMessage(null);
    const payload = Object.fromEntries(Object.entries(draft).map(([k, v]) => [k, { ...v, days: +v.days }]));
    try {
      const { data } = await (action === "save" ? apiClient.put(path, payload)
        : action === "preview" ? apiClient.post(path + "/preview", payload) : apiClient.get(path));
      setRows(data);
      setDraft(Object.fromEntries(Object.entries(data).map(([k, v]) => [k, v.config])));
      setReview(action === "preview");
      if (action === "save") {
        setMessage(["success", "تنظیمات ذخیره شد. حذف در ساعت تعیین‌شده اجرا می‌شود."]);
        onSaved?.();
      }
    } catch {
      setMessage(["error", "درخواست انجام نشد. تنظیمات را بررسی و دوباره تلاش کنید."]);
    } finally { setBusy(false); }
  }
  function change(k, field, value) {
    setDraft({ ...draft, [k]: { ...draft[k], [field]: value } });
    setMessage(null);
    setReview(false);
  }
  const valid = Object.values(draft).every(v => validDays(v.days) && v.clock);
  return <Paper variant="outlined" sx={{ mb: 2, borderRadius: 2 }}>
    <Button startIcon={<ScheduleOutlined />} aria-expanded={open} disabled={busy}
      sx={{ px: 2, py: 1.25 }} onClick={() => {
        setOpen(!open);
        if (!open) { setRows(null); setReview(false); request("read"); }
      }}>تنظیمات نگهداری و حذف خودکار سوابق {open ? "−" : "+"}</Button>
    <Collapse in={open}>
      <Stack spacing={2} sx={{ p: 2, pt: 0.5 }}>
        <Typography variant="body2" color="text.secondary">برای همهٔ سایت‌ها، روزانه به وقت تهران. {notes[module]}</Typography>
        {rows && <Typography variant="body2" color="text.secondary">ساعت‌ها به وقت تهران است. اگر سرویس در ساعت حذف در دسترس نباشد، آخرین نوبت عقب‌افتاده پس از راه‌اندازی اجرا می‌شود.</Typography>}
        {rows && Object.entries(rows).map(([k, r]) => {
          const cfg = draft[k];
          return <Box key={k}>
            <Divider sx={{ mb: 1.5 }} />
            <Stack spacing={1.25}>
              <Stack direction="row" alignItems="center" gap={1} flexWrap="wrap">
                <Typography fontWeight={700}>{labels[k][0]}</Typography>
                <Chip size="small" label={fa(r.total) + (k === "dispatch" ? " رویداد" : " رکورد")} />
                {k === "dispatch" && <Chip size="small" label={fa(r.devices) + " ردیف تحویل"} />}
              </Stack>
              {k === "dispatch" && !r.enabled && <Alert severity="info">حذف تاریخچه ارسال هنوز فعال نشده است. با تأیید و ذخیره، سوابق قبلی هم در نوبت بعدی بررسی می‌شوند.</Alert>}
              <Stack direction={{ xs: "column", sm: "row" }} gap={1.5}>
                <TextField size="small" label="مدت نگهداری (روز)" value={cfg.days} disabled={busy}
                  inputProps={{ inputMode: "numeric", maxLength: 4 }} error={!validDays(cfg.days)}
                  helperText={!validDays(cfg.days) ? "بین ۱ تا ۳۶۵۰ روز" : ""}
                  onChange={e => { const v = digits(e.target.value); if (/^[0-9]*$/.test(v)) change(k, "days", v); }} />
                <TextField type="time" size="small" label="ساعت حذف" value={cfg.clock} disabled={busy}
                  InputLabelProps={{ shrink: true }} inputProps={{ dir: "ltr", step: 60 }}
                  onChange={e => change(k, "clock", e.target.value)} />
              </Stack>
              {validDays(cfg.days) && <Typography variant="body2">این سوابق {labels[k][1]}، به مدت {fa(cfg.days)} روز نگهداری و سپس در نوبت روزانه پاک می‌شوند.</Typography>}
              <Typography variant="body2">قدیمی‌ترین {r.legacy ? "زمان ثبت معلوم" : "رکورد"} · {r.legacy && !r.oldest ? "نامشخص" : date(r.oldest)}</Typography>
              {!!r.legacy && <Typography variant="body2" color="text.secondary">زمان ثبت {fa(r.legacy)} پیام قدیمی در دسترس نیست. اولین انقضای موجود · {date(r.first_expiry)}</Typography>}
              <Typography variant="body2" color="text.secondary">{r.last
                ? `آخرین اجرای موفق${r.last.catch_up ? " (جبرانی)" : ""} · ${date(r.last.at)} · ${fa(r.last.removed)}${k === "dispatch" ? " رویداد و " + fa(r.last.devices) + " ردیف تحویل" : " رکورد"} حذف شد${r.last.groups ? " و " + fa(r.last.groups) + " گروه خطا پاک شد" : ""}`
                : "هنوز اجرای موفقی در این بخش ثبت نشده است."}</Typography>
              {review && <Alert severity={r.eligible ? "warning" : "info"}>اکنون {fa(r.eligible)} {k === "dispatch" ? "رویداد و " + fa(r.eligible_devices) + " ردیف تحویل" : "رکورد"} مشمول حذف است.</Alert>}
            </Stack>
          </Box>;
        })}
        {review && <Typography variant="body2">این بررسی داده‌ای حذف نکرد. تعداد واقعی در زمان اجرا محاسبه می‌شود. حذف سوابق قدیمی قابل برگشت از طریق پنل نیست.</Typography>}
        {message && <Alert severity={message[0]}>{message[1]}</Alert>}
        <Stack direction="row" gap={1} flexWrap="wrap">
          {rows && <Button variant="contained" disabled={busy || !valid} onClick={() => request(review ? "save" : "preview")}>{review ? "تأیید و ذخیره تنظیمات" : "پیش‌نمایش حذف"}</Button>}
          <Button disabled={busy} onClick={() => request("read")}>{busy ? "در حال بررسی…" : "بازخوانی تنظیمات ذخیره‌شده"}</Button>
        </Stack>
      </Stack>
    </Collapse>
  </Paper>;
}
