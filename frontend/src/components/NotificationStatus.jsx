import { Chip } from "@mui/material";

export const states = {
  pending: "در انتظار ارسال", accepted: "پذیرفته‌شده توسط سرویس پوش",
  clicked: "ارسال شده", sent: "ارسال در صف پردازش شد", partial: "ارسال ناقص", failed: "ناموفق", skipped: "ردشده از صف",
  expired: "منقضی", cancelled: "لغوشده", no_devices: "بدون دستگاه",
  no_targets: "بدون گیرنده", not_accepted: "پذیرفته نشد", stale: "اشتراک منقضی",
  ineligible: "فاقد شرایط ارسال",
};

export default function Status({ value }) {
  const labels = {
    ...states, sent: "ارسال در صف پردازش شد", accepted: "مسیر ارسال پیام را پذیرفت",
    inbox_waiting: "در صندوق اندروید؛ در انتظار رسید", inbox_expired: "مهلت صندوق تمام شد؛ رسید ثبت نشده",
    device_received: "رسید دستگاه ثبت شد",
  };
  return <Chip size="small" variant="outlined"
    sx={{ height: "auto", maxWidth: "100%", "& .MuiChip-label": { whiteSpace: "normal", py: 0.4 } }}
    label={labels[value] || value}
    color={({ clicked: "success", device_received: "success", inbox_expired: "warning", accepted: "info", sent: "info", failed: "error", partial: "warning" })[value] || "default"} />;
}
