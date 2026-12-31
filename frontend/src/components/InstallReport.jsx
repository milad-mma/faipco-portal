import { Alert, Box, Card, Typography } from "@mui/material";
import { faDateTime } from "../utils/dateTimeFa";

const titles = {
  checked: "بررسی‌های سلامت نسخهٔ محلی موفق بود.",
  installed: "پرتال نصب شد.",
  updated: "پرتال به‌روزرسانی شد.",
  unchanged: "بررسی‌های نصاب موفق بود و نیازی به نصب مجدد نبود.",
  recovered: "سرویس متوقف‌شده راه‌اندازی و سلامت آن تأیید شد.",
  repaired: "نسخهٔ نصب‌شده تعمیر و بررسی شد.",
  reapplied: "همان نسخه دوباره نصب و بررسی شد.",
  forced: "نصب اجباری با موفقیت انجام شد.",
  failed: "عملیات متوقف شد.",
};
const labels = {
  skipped: "اجرا نشد", attempted: "شروع شد، پایان تأیید نشد", reused: "استفاده از نصب موجود",
  apt: "اجرای apt", pip: "اجرای pip", reinstalled: "نصب مجدد", cached: "بازیابی از کش تأییدشده",
  clean: "نصب تازه با npm ci", validated: "ساخته و تأیید شد", done: "انجام شد",
  unchanged: "اجرا شد، نسخهٔ ساختار تغییر نکرد", upgraded: "نسخهٔ ساختار تغییر کرد", verified: "بررسی و تأیید شد",
  both: "بک‌اند و Nginx", "faipco-backend": "بک‌اند", nginx: "Nginx",
};
const warnings = {
  tls: "تمدید گواهی HTTPS انجام نشد.", routes: "مسیرهای API را بررسی کنید.",
  apk: "نسخهٔ اپ اندروید تأیید نشد.", cleanup: "پاک‌سازی فایل‌های موقت کامل نشد.",
  branding: "اعمال نشان سایت و پیوندهای اندروید تأیید نشد.",
  broadcast: "ارسال پیام زندهٔ انتشار نسخه انجام نشد.", evidence: "اطلاعات لازم برای نصب سریع کامل نیست.",
  proxy: "تنظیمات فعلی پروکسی و دیوارهٔ آتش را بررسی کنید.",
  firewall: "محدودیت دسترسی مستقیم به پورت‌های وب را بررسی کنید.",
  sudoers: "مجوز اجرای عملیات از پنل را بررسی کنید.", installer: "هشدار نصاب را در لاگ بررسی کنید.",
};
const stages = {
  disk_check: "فضای ذخیره‌سازی", credentials: "خوانایی اطلاعات رمزگذاری‌شده",
  direct_ssl: "گواهی HTTPS", selection: "انتخاب نسخه", prerequisites: "پیش‌نیازها",
  frontend_build: "ساخت رابط کاربری", checkout: "تطبیق سورس", backend_setup: "آماده‌سازی بک‌اند",
  schema_check: "ساختار دیتابیس", migration: "ارتقای دیتابیس", metadata: "ثبت نسخه",
  services: "سرویس‌ها", activation: "فعال‌سازی", verification: "تطبیق نسخهٔ فعال",
};
const reasons = {
  credentials_before: "خواندن اطلاعات رمزگذاری‌شده تأیید نشد.", credentials_pre_schema: "بررسی کلید پیش از مهاجرت ناموفق بود.",
  disk_before: "بررسی فضای آزاد یا تعداد فایل‌های قابل ایجاد ناموفق بود.", disk_pre_schema: "فضای ذخیره‌سازی پیش از مهاجرت تأیید نشد.",
  npm_ci: "آماده‌سازی بسته‌های Node ناموفق بود.", vite_pwa: "ساخت رابط کاربری کامل نشد.",
  validate_assets: "فایل‌های ساخت جدید تأیید نشدند.", alembic: "ارتقای ساختار دیتابیس کامل نشد.",
  health: "آمادگی بک‌اند تأیید نشد.", restart: "دستور راه‌اندازی مجدد بک‌اند ناموفق بود.",
  verify_release: "تطبیق نسخهٔ منتشرشده ناموفق بود.", nginx: "پیکربندی Nginx ناموفق بود.",
  services_before: "کنترل سرویس‌ها پیش از انتشار ناموفق بود.", services_after: "کنترل سرویس‌ها پس از انتشار ناموفق بود.",
};
const duration = value => Number.isFinite(Number(value))
  ? Number(value).toLocaleString("fa-IR", { minimumFractionDigits: 2 }) + " ثانیه" : "ثبت نشد";

export default function InstallReport({ report: r, history = false }) {
  if (!r || !titles[r.kind]) return null;
  const failed = r.kind === "failed";
  const severity = failed ? "error" : r.warnings.length ? "warning" : r.kind === "unchanged" ? "info" : "success";
  const rows = [
    ...(r.origin ? [["مسیر اجرا", r.origin === "panel" ? "پنل مدیریت" : "ترمینال"]] : []),
    ...(r.run_id ? [["شناسهٔ اجرا", r.run_id.slice(0, 12)]] : []),
    ["حالت اجرا", r.mode], [r.scope === "full" ? "مدت کل" : "مدت اجرای نسخهٔ مقصد", duration(r.seconds)],
    ["کامیت قبلی", r.previous === "na" ? "—" : r.previous.slice(0, 12)],
    ["کامیت مقصد", r.target === "na" ? "—" : r.target.slice(0, 12)],
    ["پیش‌نیازهای سیستم", labels[r.system]], ["بسته‌های Python", labels[r.python]],
    ["بسته‌های Node", labels[r.node]], ["ساخت رابط کاربری", labels[r.build]],
    ["مهاجرت دیتابیس", labels[r.migration]], ["راه‌اندازی مجدد بک‌اند", labels[r.restart]],
  ];
  rows.push(["فعال‌سازی رابط کاربری", r.activation === "activated" ? "انجام شد" : labels[r.activation]]);
  if (r.started !== "none") rows.push(["راه‌اندازی در حالت تعمیر", labels[r.started]]);
  if (r.ready !== "na") rows.push(["از پایان دستور Restart تا آمادگی API", duration(r.ready)]);
  return (
    <Card variant="outlined" sx={{ p: { xs: 2, sm: 3 }, borderRadius: 3, mb: 3 }}>
      <Typography variant="subtitle1" fontWeight={700} mb={1}>
        {history ? "آخرین گزارش نصب" : "نتیجهٔ این اجرا"} · {faDateTime(Number(r.at) * 1000)}
      </Typography>
      <Alert severity={severity} role={failed && !history ? "alert" : "status"}>
        <strong>{titles[r.kind]}</strong>
        {failed && r.activation === "activated" && <div>رابط جدید فعال شد، اما بررسی نهایی موفق نبود. پیش از تلاش دوباره نسخهٔ فعال را بررسی کنید.</div>}
        {failed && r.activation === "attempted" && <div>نتیجهٔ فعال‌سازی مشخص نیست. پیش از تلاش دوباره نسخهٔ فعال را بررسی کنید.</div>}
        {failed && <div>مرحلهٔ {stages[r.phase]}، بخش <bdi>{r.part}</bdi>، کد خروج {r.exit}</div>}
        {failed && <div>{reasons[r.part] || "برای بررسی علت، خطای این مرحله را در لاگ نصب ببینید."}</div>}
        {r.warnings.map(code => <div key={code}>{warnings[code]}</div>)}
      </Alert>
      <Box component="dl" sx={{ display: "grid", gridTemplateColumns: { xs: "1fr", sm: "1fr 1fr" }, columnGap: 3, mb: 0 }}>
        {rows.map(([key, value]) => (
          <Box key={key} sx={{ display: "flex", justifyContent: "space-between", gap: 1, py: 0.75, borderBottom: 1, borderColor: "divider" }}>
            <Typography component="dt" variant="body2" color="text.secondary">{key}</Typography>
            <Typography component="dd" variant="body2" sx={{ m: 0, textAlign: "end", overflowWrap: "anywhere" }}><bdi>{value}</bdi></Typography>
          </Box>
        ))}
      </Box>
    </Card>
  );
}
