/**
 * صفحه گزارش اطلاعیه‌ها برای مدیران.
 * Admin (is_superuser) گزارش همه اطلاعیه‌های سیستم را می‌بیند و site_manager
 * گزارش اطلاعیه‌های رسیده به سایت(های) تحت مدیریتش را؛ با فیلتر سایت.
 */
import { useCallback } from "react";
import { Box, Card, Stack, Typography } from "@mui/material";
import { fetchAdminReport, fetchSiteReport } from "../api/notices";
import NoticeReportTable from "../components/NoticeReportTable";
import SiteFilterSelect, { useReportSite, SiteFilterScope } from "../components/SiteFilterSelect";
import { useAuth } from "../context/AuthContext";
import ModuleNotificationTemplates from "../components/ModuleNotificationTemplates";

// کامپوننت صفحه؛ بر اساس نقش کاربر منبع گزارش (ادمین/سایت) را انتخاب و جدول را رندر می‌کند
export default function NoticeReportsPage() {
  const { user } = useAuth();
  // Admin واقعی همه اطلاعیه‌های سیستم را می‌بیند؛ site_manager فقط
  // اطلاعیه‌هایی که به سایت(های) تحت مدیریتش رسیده — از هر فرستنده‌ای، نه
  // فقط اطلاعیه‌های خودش (که آن یکی در تب «ارسالی» داخل صفحه اطلاعیه‌ها است).
  const isFullAdminReport = Boolean(user?.is_superuser);

  return (
    <Box>
      <Typography variant="h5" fontWeight={700} sx={{ mb: 0.5 }}>
        گزارش اطلاعیه‌ها
      </Typography>
      <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
        {isFullAdminReport
          ? "همه اطلاعیه‌های ارسال‌شده در سیستم — چه کسی، چه زمانی، برای چه کسانی فرستاده و چند نفر دیده‌اند"
          : "همه اطلاعیه‌هایی که به سایت(های) تحت مدیریت شما رسیده — از هر فرستنده‌ای، نه فقط اطلاعیه‌های خودتان"}
      </Typography>

      <SiteFilterScope permission="notices.site_report">
        <NoticeReportsPageContent isFullAdminReport={isFullAdminReport} />
      </SiteFilterScope>
      <ModuleNotificationTemplates module="notices" title="متن اعلان اطلاعیه‌ها" />
    </Box>
  );
}

function NoticeReportsPageContent({ isFullAdminReport }) {
  const [siteId, setSiteId] = useReportSite();  // سایت انتخاب‌شده در فیلتر؛ null = همه سایت‌ها
  const fetchPage = useCallback((page, size, signal) => {
    const fetchReport = isFullAdminReport ? fetchAdminReport : fetchSiteReport;
    return fetchReport(page, size, siteId, signal);
  }, [isFullAdminReport, siteId]);

  return (
    <>
      {/* فیلتر سایت */}
      <Stack direction="row" sx={{ mb: 2 }}>
        <SiteFilterSelect value={siteId} permission="notices.site_report" onChange={setSiteId} />
      </Stack>

      {/* جدول صفحه‌بندی‌شده گزارش؛ با تغییر سایت (reloadKey) دوباره بارگذاری می‌شود */}
      <Card variant="outlined" sx={{ borderRadius: 3, p: 1 }}>
        <NoticeReportTable
          fetchPage={fetchPage}
          siteId={siteId}
          showSender
          allowDelete
          reloadKey={siteId}
        />
      </Card>
    </>
  );
}
