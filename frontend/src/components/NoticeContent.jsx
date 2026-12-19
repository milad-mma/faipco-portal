import { useState } from "react";
import { Alert, Button, Stack, Typography } from "@mui/material";
import { fetchMyAttendanceCardBlob, fetchMyPayrollReceiptBlob } from "../api/notices";
import AccessGateDialog from "../components/AccessGateDialog";
import PictureAsPdfOutlinedIcon from "@mui/icons-material/PictureAsPdfOutlined";
import NoticeAttachments from "../components/NoticeAttachments";
import LinkifiedText from "../components/LinkifiedText";
import { openReceiptBrowserPrint } from "../services/receiptBrowserPrint";

/**
 * یک Blob را با نام فایل داده‌شده دانلود می‌کند (لینک موقت با خصیصه download).
 * این روش به‌جای window.open استفاده می‌شود چون در PWA نصب‌شده (Standalone) تب جدیدی
 * برای نمایش PDF وجود ندارد؛ فایل مستقیماً در پوشه Download دستگاه ذخیره می‌شود.
 * URL موقت پس از ۶۰ ثانیه آزاد می‌شود.
 */
function triggerBlobDownload(blob, filename) {
  const url = window.URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  document.body.appendChild(link);
  try {
    // Browser extensions/download managers can take over the link and even throw
    // after receiving the file. This does not indicate an API/PDF failure.
    link.click();
  } catch (error) {
    console.warn("Receipt download handed to browser or download manager:", error?.name || "unknown");
  } finally {
    document.body.removeChild(link);
    setTimeout(() => window.URL.revokeObjectURL(url), 60_000);
  }
}

// فیش حقوقی کاربر برای یک اطلاعیه را دانلود می‌کند.
// ورودی: شناسه اطلاعیه، setter پیام خطا و تابعی برای باز کردن دیالوگ پیش‌نیاز دسترسی (در پاسخ ۴۰۳)
async function downloadPayrollReceipt(noticeId, setDownloadError, onGateBlocked) {
  setDownloadError("");
  try {
    const blob = await fetchMyPayrollReceiptBlob(noticeId);
    triggerBlobDownload(blob, `فیش-حقوقی-${noticeId}.pdf`);
  } catch (err) {
    // ۴۰۳ یعنی پیش‌نیاز دسترسی انجام نشده؛ به‌جای پیام خطای عمومی، دیالوگ راهنما باز می‌شود
    if (err.response?.status === 403) {
      // پیام سرور پاس داده می‌شود؛ اگر سرور دلیلی نداد null (نه رشته خالی) فرستاده می‌شود
      // تا دیالوگ متن عمومی و بدون عدد نشان دهد
      onGateBlocked?.(err.response?.data?.detail || null);
      return;
    }
    setDownloadError(
      err.response?.status === 404
        ? "فیشی برای شما در این اطلاعیه یافت نشد."
        : !err.response
          ? "وضعیت دانلود در مرورگر مشخص نیست. اگر دانلودمنیجر فایل را دریافت کرده، نیازی به اقدام نیست؛ در غیر این صورت دوباره تلاش کنید."
          : "دانلود فیش با خطا مواجه شد."
    );
  }
}

// فیش کارکرد کاربر برای یک اطلاعیه را دانلود می‌کند؛ ورودی‌ها و رفتار خطا مانند downloadPayrollReceipt
async function downloadAttendanceCard(noticeId, setDownloadError, onGateBlocked) {
  setDownloadError("");
  try {
    const blob = await fetchMyAttendanceCardBlob(noticeId);
    triggerBlobDownload(blob, `فیش-کارکرد-${noticeId}.pdf`);
  } catch (err) {
    // ۴۰۳ یعنی پیش‌نیاز دسترسی انجام نشده؛ به‌جای پیام خطای عمومی، دیالوگ راهنما باز می‌شود
    if (err.response?.status === 403) {
      // پیام سرور پاس داده می‌شود؛ اگر سرور دلیلی نداد null (نه رشته خالی) فرستاده می‌شود
      // تا دیالوگ متن عمومی و بدون عدد نشان دهد
      onGateBlocked?.(err.response?.data?.detail || null);
      return;
    }
    setDownloadError(
      err.response?.status === 404
        ? "فیشی برای شما در این اطلاعیه یافت نشد."
        : !err.response
          ? "وضعیت دانلود در مرورگر مشخص نیست. اگر دانلودمنیجر فایل را دریافت کرده، نیازی به اقدام نیست؛ در غیر این صورت دوباره تلاش کنید."
          : "دانلود فیش با خطا مواجه شد."
    );
  }
}

// Method 1: same browser print/save approach as office automation.
async function browserPrintReceipt(noticeId, kind, setDownloadError, onGateBlocked) {
  setDownloadError("");
  try {
    await openReceiptBrowserPrint(noticeId, kind);
  } catch (err) {
    if (err.response?.status === 403) {
      onGateBlocked?.(err.response?.data?.detail || null);
      return;
    }
    setDownloadError(err.message === "POPUP_BLOCKED"
      ? "مرورگر پنجره پیش‌نمایش را مسدود کرده است. اجازه باز شدن پنجره را بدهید یا از روش جایگزین استفاده کنید."
      : err.response?.status === 404 ? "فیشی برای شما در این اطلاعیه یافت نشد."
      : "آماده‌سازی پیش‌نمایش چاپ با خطا مواجه شد. می‌توانید از دانلود جایگزین استفاده کنید.");
  }
}

export default function NoticeContent({ notice, detail = false }) {
  const [downloadError, setDownloadError] = useState("");
  const [gateOpen, setGateOpen] = useState(false);
  const [gateMessage, setGateMessage] = useState(null);
  function openGate(message) {
    setGateMessage(message || null);
    setGateOpen(true);
  }
  const isPayroll = notice.notice_type === "payroll";
  const isAttendanceCard = notice.notice_type === "attendance_card";
  return (
    <>
      {notice.body && (
        <Typography
          variant={detail ? "body1" : "body2"}
          color={detail ? "text.primary" : "text.secondary"}
          sx={{
            mb: isPayroll || isAttendanceCard ? 1.5 : 0,
            whiteSpace: "pre-wrap",
            lineHeight: detail ? 2.15 : undefined,
            wordBreak: "break-word",
          }}
        >
          <LinkifiedText text={notice.body} />
        </Typography>
      )}
      {/* پیوست‌های تصویر/PDF؛ فقط لینک، فایل با کلیک گرفته می‌شود */}
      <NoticeAttachments items={notice.attachment_items} />
      {/* دانلود فیش حقوقی (اگر برای این کاربر فیشی در اطلاعیه وجود دارد) */}
      {isPayroll && (
        <>
          {notice.has_my_payroll_receipt ? (
            <Stack direction="row" spacing={1} useFlexGap flexWrap="wrap">
            <Button size="small" variant="contained" onClick={(e) => {
              e.stopPropagation();
              browserPrintReceipt(notice.id, "payroll", setDownloadError, openGate);
            }}>چاپ / ذخیره PDF (مرورگر)</Button>
            <Button
              size="small"
              variant="outlined"
              startIcon={<PictureAsPdfOutlinedIcon />}
              onClick={(e) => {
                e.stopPropagation();
                downloadPayrollReceipt(notice.id, setDownloadError, openGate);
              }}
            >
              دانلود PDF (روش جایگزین)
            </Button>
            </Stack>
          ) : (
            <Typography variant="caption" color="text.secondary">
              فیشی برای شما در این اطلاعیه یافت نشد.
            </Typography>
          )}
          {downloadError && (
            <Alert severity="error" sx={{ mt: 1 }}>
              {downloadError}
            </Alert>
          )}
        </>
      )}
      {/* دانلود فیش کارکرد (اگر برای این کاربر کارتی در اطلاعیه وجود دارد) */}
      {isAttendanceCard && (
        <>
          {notice.has_my_attendance_card ? (
            <Stack direction="row" spacing={1} useFlexGap flexWrap="wrap">
            <Button size="small" variant="contained" onClick={(e) => {
              e.stopPropagation();
              browserPrintReceipt(notice.id, "attendance", setDownloadError, openGate);
            }}>چاپ / ذخیره PDF (مرورگر)</Button>
            <Button
              size="small"
              variant="outlined"
              startIcon={<PictureAsPdfOutlinedIcon />}
              onClick={(e) => {
                e.stopPropagation();
                downloadAttendanceCard(notice.id, setDownloadError, openGate);
              }}
            >
              دانلود PDF (روش جایگزین)
            </Button>
            </Stack>
          ) : (
            <Typography variant="caption" color="text.secondary">
              کارتی برای شما در این اطلاعیه یافت نشد.
            </Typography>
          )}
          {downloadError && (
            <Alert severity="error" sx={{ mt: 1 }}>
              {downloadError}
            </Alert>
          )}
        </>
      )}
      {/* دیالوگ پیش‌نیاز دسترسی: وقتی سرور برای دانلود فیش ۴۰۳ می‌دهد باز می‌شود و
          راه رفع را نشان می‌دهد. */}
      <AccessGateDialog
        open={gateOpen}
        message={gateMessage}
        onClose={() => setGateOpen(false)}
      />
    </>
  );
}
