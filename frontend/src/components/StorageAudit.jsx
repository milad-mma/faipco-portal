import { useState } from "react";
import { Alert, Button, Card, Stack, Typography } from "@mui/material";
import { apiClient } from "../api/client";

const modules = { employees:"تصاویر پرسنل", family:"خانواده", insurance:"بیمه", notices:"اطلاعیه‌ها",
  android:"اپ اندروید", branding:"ظاهر پرتال", automation:"اتوماسیون", recruitment:"استخدام" };
const n = x => Number(x).toLocaleString("fa-IR");
const size = bytes => (bytes/1048576).toLocaleString("fa-IR",{maximumFractionDigits:2}) + " MiB";

export default function StorageAudit() {
  const [report,setReport]=useState(null);
  const [error,setError]=useState("");
  const [busy,setBusy]=useState(false);
  async function check(copy=false) {
    if (copy && !window.confirm("از اطلاعات فعلی بکاپ گرفته‌اید؟ فایل‌ها روی دیسک خصوصی کپی می‌شوند. محتوای اصلی دیتابیس در این مرحله حفظ می‌شود.")) return;
    setBusy(true);
    setError("");
    try {
      const opts={timeout:3600000};
      const response=copy ? await apiClient.post("/backup/storage-copy",{},opts) : await apiClient.get("/backup/storage-check",opts);
      setReport(response.data);
    } catch(e) {
      setError(e.response?.data?.detail || "عملیات کامل نشد. قبل از تلاش مجدد، گزارش سلامت را بازخوانی کنید.");
    } finally { setBusy(false); }
  }
  return <Card variant="outlined" sx={{p:2.5,mb:3,borderRadius:3}}>
    <Stack spacing={1.5}>
      <Typography fontWeight={700}>انتقال و سلامت فایل‌ها</Typography>
      <Typography variant="body2" color="text.secondary">بررسی حجم و تطبیق فایل‌های تمام سایت‌ها با مشخصات ثبت‌شده. این عملیات ممکن است چند دقیقه طول بکشد.</Typography>
      <Button disabled={busy} variant="outlined" onClick={()=>check()}>{busy?"در حال پردازش…":"بررسی سلامت فایل‌ها"}</Button>
      {error && <Alert severity="error">{error}</Alert>}
      {report && <>
        <Typography variant="body2">فضای آزاد {size(report.free)} · حداقل حجم انتقال {size(report.required)}</Typography>
        {Object.entries(report.groups).map(([key,g])=><Stack key={key} spacing={0.5} sx={{borderTop:1,borderColor:"divider",pt:1}}>
          <Typography fontWeight={600} variant="body2">{modules[key]} · {n(g.count)} فایل · {size(g.size)}</Typography>
          <Typography variant="body2" color={g.missing||g.damaged?"error":"text.secondary"}>
            مفقود {n(g.missing)} · ناسازگار {n(g.damaged)}{!["automation","recruitment"].includes(key) && " · بدون ارجاع " + n(g.unlinked)}
          </Typography>
        </Stack>)}
        <Alert severity={report.legacy?"warning":"info"}>محتوای قدیمی داخل دیتابیس‌ · {n(report.legacy)} مورد، در انتظار کپی · {n(report.pending)} مورد.
          {!!report.legacy && " پس از کپی، بکاپ دوتایی جدید بگیرید و بازیابی را در محیط تست بررسی کنید. حذف محتوای قدیمی فقط با دستور جداگانه مدیر سرور انجام می‌شود."}</Alert>
        {report.pending>0 && <Button variant="contained" disabled={busy||report.free<report.required+67108864}
          onClick={()=>check(true)}>کپی و تطبیق فایل‌های قدیمی بدون حذف</Button>}
      </>}
    </Stack>
  </Card>;
}
