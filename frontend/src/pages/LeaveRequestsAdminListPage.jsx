import {listAttendanceMarks,changeAttendanceMark} from "../api/leaveRequests";
import {gregorianToJalali} from "../utils/jalaliDate";
import LeaveConflict from "../components/LeaveConflict";
import { useEffect, useMemo, useState } from "react";
import { compactTableSx, faDateTime, hideXs, onlyXs } from "../utils/dateTimeFa";
import {
  Alert, Dialog, DialogTitle, DialogContent, DialogActions, CircularProgress,
  Box,
  Button,
  Card,
  Chip,
  IconButton,
  MenuItem,
  Snackbar,
  Stack,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TablePagination,
  TableRow,
  TableSortLabel,
  TextField,
  Typography,
} from "@mui/material";
import CheckOutlinedIcon from "@mui/icons-material/CheckOutlined";
import DeleteOutlineIcon from "@mui/icons-material/DeleteOutline";
import CloseOutlinedIcon from "@mui/icons-material/CloseOutlined";
import FileDownloadOutlinedIcon from "@mui/icons-material/FileDownloadOutlined";
import BackLink from "../components/BackLink";
import SearchField from "../components/SearchField";
import JalaliDateTimePicker from "../components/JalaliDateTimePicker";
import TimeSelect24 from "../components/TimeSelect24";
import { useAuth } from "../context/AuthContext";
import { fetchMyAccessibleSites, fetchSites } from "../api/sites";
import {
  adminDeleteLeaveRequest,
  adminUpdateLeaveRequest,
  exportLeaveRequests,
  fetchAllLeaveRequestsForSite,
  fetchLeaveRequestTypes,
} from "../api/leaveRequestsAdmin";
import useDebounced from "../hooks/useDebounced";

// برچسب و رنگ چیپ هر وضعیت درخواست
const STATUS_LABELS = {
  pending: "در حال بررسی",
  approved: "تائید شده",
  rejected: "رد شده",
  cancelled: "ابطال شده",
};
const STATUS_COLORS = {
  pending: "warning",
  approved: "success",
  rejected: "error",
  cancelled: "default",
};

// ساعت فشرده‌ی عددی (مثلاً 830) را به رشته‌ی «08:30» تبدیل می‌کند؛ null -> خط تیره
function formatCompactTime(compact) {
  if (compact == null) return "—";
  const hour = Math.floor(compact / 100);
  const minute = compact % 100;
  return `${String(hour).padStart(2, "0")}:${String(minute).padStart(2, "0")}`;
}

// آیا امروز جزو بازه‌ی خودِ مرخصی/ماموریت است (نه تاریخ ثبت)؛ ساعتی: تاریخ شروع = امروز، روزانه: امروز بین شروع و پایان.
// درخواست‌های رد/ابطال‌شده هرگز «امروز فعال» نیستند.
function isRequestActiveToday(item) {
  if (
    item.status === "rejected" ||
    item.status === "cancelled" ||
    !item.start_date
  )
    return false;
  // هم‌پوشانی [شروع، پایان] با امروز — همان قاعده‌ی سرور. قبلاً برای درخواست ساعت‌دار فقط «شروع = امروز» حساب
  // می‌شد و ماموریت/مرخصی ساعت‌داری که از دیروز شروع شده و تا امروز ادامه دارد در کارت «امروز» نمی‌آمد
  // (در حالی که در فهرست کامل بود)
  const today = new Date();
  today.setHours(0, 0, 0, 0);
  const start = new Date(item.start_date);
  start.setHours(0, 0, 0, 0);
  const end = item.end_date ? new Date(item.end_date) : start;
  end.setHours(0, 0, 0, 0);
  return today.getTime() >= start.getTime() && today.getTime() <= end.getTime();
}

// رشته‌ی «HH:MM» را به عدد فشرده‌ی HHMM تبدیل می‌کند (فرمت ذخیره‌ی ساعت در سرور)
function timeStringToCompact(timeStr) {
  if (!timeStr) return null;
  const [h, m] = timeStr.split(":").map(Number);
  return h * 100 + m;
}

// عدد فشرده‌ی HHMM را به رشته‌ی «HH:MM» تبدیل می‌کند؛ null -> رشته‌ی خالی (برای مقدار اولیه‌ی فرم)
function compactTimeToString(compact) {
  if (compact == null) return "";
  const hour = Math.floor(compact / 100);
  const minute = compact % 100;
  return `${String(hour).padStart(2, "0")}:${String(minute).padStart(2, "0")}`;
}

// Date را به رشته‌ی YYYY-MM-DD به وقت محلی تبدیل می‌کند؛ null -> null
function toDateOnly(date) {
  if (!date) return null;
  const d = new Date(date);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

// متن «مدت» که همیشه از شروع/پایان محاسبه می‌شود: ساعتی به ساعت و دقیقه، روزانه به تعداد روز؛ تردد فراموش‌شده مدت ندارد
function approverLabel(item) {
  if (item.status === "pending") {
    if (!item.current_approver_name) return "";
    const sub = item.current_approver_substitute_name ? ` (جانشین: ${item.current_approver_substitute_name})` : "";
    return `تأییدکننده: ${item.current_approver_name}${sub}`;
  }
  if (item.status === "cancelled") return "";
  const name = item.approved_by_name || item.current_approver_name;
  return name ? `${item.status === "rejected" ? "ردکننده" : "تأییدکننده"}: ${name}` : "";
}

function formatDuration(item) {
  if (item.is_forgotten_punch || item.is_exit_permit) return "—";
  if (item.start_hour != null && item.end_hour != null) {
    const startMinutes =
      Math.floor(item.start_hour / 100) * 60 + (item.start_hour % 100);
    const endMinutes =
      Math.floor(item.end_hour / 100) * 60 + (item.end_hour % 100);
    let diff = endMinutes - startMinutes;
    if (diff < 0) diff += 24 * 60; // عبور از نیمه‌شب (شیفت شب): ۲۳:۰۰ تا ۰۱:۰۰ = ۲ ساعت
    if (diff <= 0) return "—";
    const h = Math.floor(diff / 60);
    const m = diff % 60;
    return h > 0 ? `${h} ساعت${m > 0 ? ` و ${m} دقیقه` : ""}` : `${m} دقیقه`;
  }
  if (item.start_date && item.end_date) {
    const start = new Date(item.start_date);
    const end = new Date(item.end_date);
    const days = Math.round((end - start) / (1000 * 60 * 60 * 24)) + 1;
    return days > 0 ? `${days} روز` : "—";
  }
  return "—";
}

/**
 * متن قابل ویرایش درجا: با کلیک به فیلد متنی تبدیل می‌شود.
 * ورودی: مقدار فعلی، onSave(متن جدید) و multiline. Enter (تک‌خطی) ذخیره و Escape انصراف است.
 */
function EditableText({ value, onSave, multiline }) {
  const [editing, setEditing] = useState(false); // حالت ویرایش
  const [draft, setDraft] = useState(value || ""); // متن در حال ویرایش
  const [saving, setSaving] = useState(false);

  if (!editing) {
    return (
      <Box
        onClick={() => {
          setDraft(value || "");
          setEditing(true);
        }}
        sx={{
          cursor: "pointer",
          minHeight: 24,
          "&:hover": { bgcolor: "action.hover" },
          borderRadius: 1,
          px: 0.5,
        }}
      >
        {value || "—"}
      </Box>
    );
  }
  return (
    <Stack direction="row" spacing={0.5} alignItems="center">
      <TextField
        size="small"
        autoFocus
        value={draft}
        onChange={(e) => setDraft(e.target.value)}
        multiline={multiline}
        onKeyDown={(e) => {
          if (e.key === "Enter" && !multiline) handleSave();
          if (e.key === "Escape") setEditing(false);
        }}
      />
      <IconButton
        size="small"
        color="success"
        disabled={saving}
        onClick={handleSave}
      >
        <CheckOutlinedIcon fontSize="small" />
      </IconButton>
      <IconButton
        size="small"
        onClick={() => setEditing(false)}
        disabled={saving}
      >
        <CloseOutlinedIcon fontSize="small" />
      </IconButton>
    </Stack>
  );

  // ذخیره‌ی متن پیش‌نویس و خروج از حالت ویرایش
  async function handleSave() {
    setSaving(true);
    await onSave(draft);
    setSaving(false);
    setEditing(false);
  }
}

/**
 * انتخاب‌گر قابل ویرایش درجا: با کلیک به Select تبدیل می‌شود و با انتخاب گزینه بلافاصله ذخیره می‌کند.
 * ورودی: مقدار فعلی، گزینه‌ها ({ value, label })، onSave(مقدار جدید) و renderValue برای نمایش حالت غیرویرایش.
 */
function EditableSelect({ value, options, onSave, renderValue }) {
  const [editing, setEditing] = useState(false);
  const [saving, setSaving] = useState(false);

  if (!editing) {
    return (
      <Box
        onClick={() => setEditing(true)}
        sx={{
          cursor: "pointer",
          minHeight: 24,
          "&:hover": { bgcolor: "action.hover" },
          borderRadius: 1,
          px: 0.5,
        }}
      >
        {renderValue(value)}
      </Box>
    );
  }
  return (
    <TextField
      select
      size="small"
      autoFocus
      value={value}
      disabled={saving}
      onChange={async (e) => {
        setSaving(true);
        await onSave(e.target.value);
        setSaving(false);
        setEditing(false);
      }}
      onBlur={() => setEditing(false)}
      sx={{ minWidth: 140 }}
    >
      {options.map((o) => (
        <MenuItem key={o.value} value={o.value}>
          {o.label}
        </MenuItem>
      ))}
    </TextField>
  );
}

// متن بازه‌ی یک درخواست: ساعتی «تاریخ — شروع تا پایان»، روزانه «تاریخ تا تاریخ»؛ تردد فراموش‌شده فقط یک لحظه (تاریخ + ساعت تردد)
function rangeLabel(item) {
  const fa = (d) => (d ? new Date(d).toLocaleDateString("fa-IR") : "—");
  // عبور از نیمه‌شب (شیفت شب): پایانِ کوچک‌تر از شروع یعنی بامداد روز بعد
  const nextDay =
    item.start_hour != null && item.end_hour != null && item.end_hour < item.start_hour ? " (بامداد روز بعد)" : "";
  if (item.is_forgotten_punch)
    return `${fa(item.start_date)} — تردد ساعت ${formatCompactTime(item.start_hour)}`;
  if (item.is_exit_permit)
    return `${fa(item.start_date)} — خروج ساعت ${formatCompactTime(item.start_hour)}`;
  if (item.start_hour != null)
    return `${fa(item.start_date)} — ${formatCompactTime(item.start_hour)} تا ${formatCompactTime(item.end_hour)}${nextDay}`;
  // روزانه‌ی یک‌روزه (بدون تاریخ پایان) فقط یک تاریخ
  return !item.end_date || fa(item.end_date) === fa(item.start_date)
    ? fa(item.start_date)
    : `${fa(item.start_date)} تا ${fa(item.end_date)}`;
}

// برچسب چیپ وضعیت؛ تردد فراموش‌شده‌ی منتظر مسئول نیروی انسانی برچسب جدا دارد
function statusChipLabel(item) {
  if (item.cancellation_stage === "hr") return "ابطال در انتظار منابع انسانی";
  if (item.cancellation_stage === "supervisor") return "ابطال در انتظار سرپرست";
  if (item.coverage === "external") return "تأیید و اعمال شده";
  if (item.coverage === "unverified") return "تأیید شده";
  if (item.status === "approved" && item.accept_code === 8) return "تأیید شده، در انتظار تردد";
  if (item.status === "approved" && item.accept_code === 0) return "تأیید و اعمال شده";
  return item.awaiting_hr
    ? "در انتظار منابع انسانی"
    : STATUS_LABELS[item.status];
}

/**
 * بازه‌ی زمانی قابل ویرایش درجا؛ فیلدها بسته به نوع درخواست:
 * تردد فراموش‌شده (تاریخ + ساعت)، ساعتی (تاریخ + شروع + پایان)، روزانه (تاریخ شروع + پایان).
 * ورودی: درخواست و onSave(payload) با کلیدهای start_date/end_date/start_hour/end_hour.
 */
function EditableTimeRange({ item, onSave }) {
  const isHourly = item.start_hour != null; // درخواست ساعتی
  // تردد فراموش‌شده یا مجوز خروج: فقط تاریخ + یک ساعت
  const isPunch = Boolean(item.is_forgotten_punch || item.is_exit_permit);
  const timeLabel = item.is_exit_permit ? "ساعت خروج" : "ساعت تردد";
  const [editing, setEditing] = useState(false);
  const [saving, setSaving] = useState(false);
  const [startDate, setStartDate] = useState(
    item.start_date ? new Date(item.start_date) : new Date(),
  );
  const [endDate, setEndDate] = useState(
    item.end_date || item.start_date ? new Date(item.end_date || item.start_date) : new Date(),
  );
  const [startTimeStr, setStartTimeStr] = useState(
    compactTimeToString(item.start_hour) || "08:00",
  );
  const [endTimeStr, setEndTimeStr] = useState(
    compactTimeToString(item.end_hour) || "10:00",
  );

  if (!editing) {
    const label = rangeLabel(item);
    return (
      <Box
        onClick={() => setEditing(true)}
        sx={{
          cursor: "pointer",
          minHeight: 24,
          "&:hover": { bgcolor: "action.hover" },
          borderRadius: 1,
          px: 0.5,
        }}
      >
        {label}
      </Box>
    );
  }

  // ساخت payload متناسب با نوع درخواست و ذخیره
  async function handleSave() {
    setSaving(true);
    const payload = { start_date: toDateOnly(startDate) };
    if (isPunch) {
      payload.start_hour = timeStringToCompact(startTimeStr);
    } else if (isHourly) {
      payload.start_hour = timeStringToCompact(startTimeStr);
      payload.end_hour = timeStringToCompact(endTimeStr);
    } else {
      payload.end_date = toDateOnly(endDate);
    }
    await onSave(payload);
    setSaving(false);
    setEditing(false);
  }

  return (
    <Stack
      direction="row"
      spacing={1}
      alignItems="center"
      sx={{ minWidth: 260 }}
    >
      {isPunch ? (
        <>
          <JalaliDateTimePicker
            value={startDate}
            onChange={setStartDate}
            label={item.is_exit_permit ? "تاریخ" : "تاریخ تردد"}
            showTime={false}
          />
          <TimeSelect24
            label={timeLabel}
            value={startTimeStr}
            onChange={setStartTimeStr}
          />
        </>
      ) : isHourly ? (
        <>
          <JalaliDateTimePicker
            value={startDate}
            onChange={setStartDate}
            label="تاریخ"
            showTime={false}
          />
          <TimeSelect24
            label="شروع"
            value={startTimeStr}
            onChange={setStartTimeStr}
          />
          <TimeSelect24
            label="پایان"
            value={endTimeStr}
            onChange={setEndTimeStr}
          />
        </>
      ) : (
        <>
          <JalaliDateTimePicker
            value={startDate}
            onChange={setStartDate}
            label="تاریخ مرخصی/ماموریت"
            showTime={false}
          />
          <JalaliDateTimePicker
            value={endDate}
            onChange={setEndDate}
            label="تاریخ پایان"
            showTime={false}
          />
        </>
      )}
      <IconButton
        size="small"
        color="success"
        disabled={saving}
        onClick={handleSave}
      >
        <CheckOutlinedIcon fontSize="small" />
      </IconButton>
      <IconButton
        size="small"
        onClick={() => setEditing(false)}
        disabled={saving}
      >
        <CloseOutlinedIcon fontSize="small" />
      </IconButton>
    </Stack>
  );
}

// گزینه‌های تغییر وضعیت توسط مدیر (ابطال‌شده قابل انتخاب نیست)
const STATUS_OPTIONS = [
  { value: "pending", label: "در حال بررسی" },
  { value: "approved", label: "تائید شده" },
  { value: "rejected", label: "رد شده" },
];

/**
 * صفحه‌ی مدیریتی لیست همه‌ی درخواست‌های مرخصی/ماموریت یک سایت.
 * شامل کارت «امروز» (بدون فیلتر)، فیلترها و جست‌وجوی متنی سمت سرور (وضعیت/نوع/واحد/بازه‌ی تاریخ/جست‌وجو)، مرتب‌سازی سمت کلاینت،
 * ویرایش درجا و حذف (با مجوز مدیریت) و خروجی Excel. نقش محدود به نوع (مثل حراست) خروجی Excel و فیلتر تاریخ ندارد.
 */
export default function LeaveRequestsAdminListPage() {
  const { user } = useAuth();
  const [sites, setSites] = useState([]);
  const [manageSiteIds, setManageSiteIds] = useState(null); // سایت‌های با مجوز مدیریت؛ null = نامحدود (یا هنوز نامعلوم)
  const [siteId, setSiteId] = useState(""); // سایت انتخابی
  const [requests, setRequests] = useState(null); // درخواست‌های سایت با فیلترهای سرور؛ null = هنوز بارگذاری نشده
  const [todaySourceRequests, setTodaySourceRequests] = useState(null); // داده‌ی بدون فیلتر برای کارت «امروز»، جدا از requests
  const [types, setTypes] = useState([]); // نوع‌های درخواست سایت (برای فیلتر و ویرایش نوع)
  const [error, setError] = useState("");
  const [search, setSearch] = useState(""); // متن جست‌وجو (سمت سرور، با تأخیر)
  const debouncedSearch = useDebounced(search.trim(), 300); // متن جست‌وجوی اعمال‌شده (۳۰۰ms بعد از آخرین حرف)
  const [sortField, setSortField] = useState("submitted_at"); // ستون مرتب‌سازی
  const [sortDir, setSortDir] = useState("desc"); // جهت مرتب‌سازی
  const [statusFilter, setStatusFilter] = useState(""); // فیلتر وضعیت (سرور)
  const [typeFilter, setTypeFilter] = useState(""); // فیلتر نوع (سرور)
  const [departmentFilter, setDepartmentFilter] = useState(""); // فیلتر واحد (سرور)
  const [dateFrom, setDateFrom] = useState(null); // فیلتر بازه‌ی تاریخ مرخصی: از
  const [dateTo, setDateTo] = useState(null); // فیلتر بازه‌ی تاریخ مرخصی: تا
  const [isExporting, setIsExporting] = useState(false); // در حال تهیه‌ی خروجی Excel
  const [deletingId, setDeletingId] = useState(null); // شناسه‌ی درخواست در حال حذف
  const [toast, setToast] = useState(""); // پیام موفقیت
  const [page, setPage] = useState(0); // صفحه‌ی جاری (صفحه‌بندی سمت کلاینت)
  const [rowsPerPage, setRowsPerPage] = useState(25);

  // فیلترهایی که سمت سرور اعمال می‌شوند، تا خروجی Excel دقیقاً همان چیزی باشد که کاربر روی صفحه می‌بیند
  const serverFilters = useMemo(() => {
    const f = {};
    if (statusFilter) f.status_filter = statusFilter;
    if (typeFilter) f.type_id = typeFilter;
    if (departmentFilter) f.department = departmentFilter;
    if (dateFrom) f.date_from = toDateOnly(dateFrom);
    if (dateTo) f.date_to = toDateOnly(dateTo);
    return f;
  }, [statusFilter, typeFilter, departmentFilter, dateFrom, dateTo]);

  // بارگذاری سایت‌ها و انتخاب اولین سایت
  useEffect(() => {
    fetchSites().then((data) => {
      setSites(data);
      if (data.length > 0) setSiteId(data[0].id);
    });
    // سایت‌هایی که کاربر برایشان leave_requests.manage دارد (برای نمایش دکمه‌های ویرایش/حذف فقط در همان سایت‌ها)
    if (user?.can_manage_leave_requests) {
      fetchMyAccessibleSites("leave_requests.manage")
        .then((d) =>
          setManageSiteIds(
            d.unrestricted ? null : new Set((d.sites || []).map((s) => s.id)),
          ),
        )
        .catch(() => setManageSiteIds(null));
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // بارگذاری درخواست‌های سایت: دو درخواست هم‌زمان، یکی بدون فیلتر برای کارت «امروز» و یکی با فیلترهای سرور برای جدول.
  // کارت «امروز» باید همیشه تصویر کامل روز را نشان دهد؛ سطح دسترسی (از جمله محدودیت نوع) سمت سرور اعمال می‌شود.
  function load() {
    if (!siteId) return;
    setError("");
    // کارت «امروز» فقط درخواست‌هایی را لازم دارد که با امروز هم‌پوشانی دارند؛ به‌جای کل سابقه، همان روز از سرور خواسته می‌شود
    const todayOnly = toDateOnly(new Date());
    Promise.all([
      fetchAllLeaveRequestsForSite(siteId, {
        date_from: todayOnly,
        date_to: todayOnly,
      }),
      // جست‌وجوی متنی فقط برای جدول (خروجی Excel آن را نمی‌پذیرد)
      fetchAllLeaveRequestsForSite(siteId, {
        ...serverFilters,
        search: debouncedSearch,
      }),
    ])
      .then(([todayData, filteredData]) => {
        setTodaySourceRequests(todayData);
        setRequests(filteredData);
      })
      .catch((err) => {
        // اگر کاربر برای این سایت مجوز ندارد (403)، خودکار سراغ سایت بعدی لیست می‌رود
        // (مثلاً نقش حراست فقط برای یک سایت خاص مجوز دارد)
        if (err.response?.status === 403 && sites.length > 1) {
          const currentIndex = sites.findIndex((s) => s.id === siteId);
          const nextSite = sites[currentIndex + 1];
          if (nextSite) {
            setSiteId(nextSite.id);
            return;
          }
        }
        setTodaySourceRequests([]);
        setError(
          err.response?.data?.detail || "دریافت درخواست‌ها با خطا مواجه شد.",
        );
      });
  }

  useEffect(load, [siteId, serverFilters, debouncedSearch]);

  // حذف مدیریتی یک درخواست پس از تأیید کاربر
  async function handleDelete(item) {
    const who = item.requester_name || item.emp_no;
    if (
      !window.confirm(
        `درخواست «${item.type_title || "—"}» برای ${who} حذف شود؟ فقط اثر قطعی و بدون تغییر همین درخواست برگشت می‌خورد. در صورت نبود رسید، حذف به خود درخواست در پرتال محدود می‌شود. ثبت دستی و اصل تردد دستگاه حفظ می‌شود. این عمل قابل بازگشت نیست.`,
      )
    ) {
      return;
    }
    setError("");
    setDeletingId(item.request_id);
    try {
      await adminDeleteLeaveRequest(siteId, item.request_id, item.edit_stamp);
      setToast("درخواست حذف شد.");
      load();
    } catch (err) {
      setError(err.response?.data?.detail || "حذف درخواست با خطا مواجه شد.");
    } finally {
      setDeletingId(null);
    }
  }

  // دریافت فایل Excel با همان فیلترهای سرور و دانلود آن در مرورگر
  async function handleExport() {
    setError("");
    setIsExporting(true);
    try {
      const blob = await exportLeaveRequests(siteId, serverFilters);
      const url = window.URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = `leave-requests-${siteId}.xlsx`;
      document.body.appendChild(link);
      link.click();
      link.remove();
      window.URL.revokeObjectURL(url);
    } catch (err) {
      setError(
        err.response?.data?.detail || "تهیه خروجی Excel با خطا مواجه شد.",
      );
    } finally {
      setIsExporting(false);
    }
  }

  // مجوز ویرایش/حذف درجا فقط برای سایت‌هایی که کاربر در آن‌ها leave_requests.manage دارد (null = همه)
  const canEdit =
    Boolean(user?.can_manage_leave_requests) &&
    (manageSiteIds === null || manageSiteIds.has(siteId));
  // نقش محدود به نوع (مثل حراست): فقط مجوز به‌تفکیک نوع دارد؛ بدون خروجی Excel و بدون فیلتر بازه‌ی تاریخ (سرور هم اعمال می‌کند)
  const isTypeRestricted = Boolean(user?.leave_requests_type_restricted);

  // بارگذاری نوع‌های درخواست سایت (فقط برای کاربر دارای مجوز ویرایش)
  useEffect(() => {
    if (!siteId || !canEdit) return;
    let current = true;
    setTypes([]);
    fetchLeaveRequestTypes(siteId)
      .then(result => { if (current) setTypes(result); })
      .catch(() => { if (current) setTypes([]); });
    return () => { current = false; };
  }, [siteId, canEdit]);

  // ذخیره‌ی ویرایش درجای یک فیلد درخواست و بارگذاری مجدد لیست
  const [edit, setEdit] = useState(null);
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [editError,setEditError] = useState("");
  useEffect(()=>{setEdit(null);},[siteId]);

  async function handleFieldSave(requestId,payload) {
    const item=requests?.find(r=>r.request_id===requestId);
    if(!item) return;
    setError(""); setReason(""); setEditError("");
    if(!item.protected_workflow){
      try { await adminUpdateLeaveRequest(siteId,requestId,payload); load(); setToast("تغییرات ذخیره شد."); }
      catch(e){setError(e.response?.data?.detail || "ذخیره تغییرات ممکن نشد.");}
      return;
    }
    const next={item,payload,siteId};
    setEdit(next);
  }
  async function confirmEdit(){
    if(!edit || busy || edit.siteId!==siteId || !reason.trim()) return;
    setBusy(true);setEditError("");
    try {
      await adminUpdateLeaveRequest(siteId,edit.item.request_id,{...edit.payload,
        expected_stamp:edit.item.edit_stamp,reason:reason.trim()});
      setEdit(null);setToast("تغییرات ثبت شد.");load();
    } catch(e){setEditError(e.response?.data?.detail || "نتیجهٔ ثبت تأیید نشد. وضعیت درخواست را بررسی کنید.");}
    finally {setBusy(false);}
  }
  // کلیک روی سرستون: همان ستون جهت را برعکس می‌کند، ستون جدید صعودی شروع می‌شود
  function handleSort(field) {
    if (sortField === field) {
      setSortDir(sortDir === "asc" ? "desc" : "asc");
    } else {
      setSortField(field);
      setSortDir("asc");
    }
  }

  // فهرست واحدها از خودِ داده‌ی بارگذاری‌شده ساخته می‌شود؛ فقط واحدهایی که درخواست دارند در فیلتر ظاهر می‌شوند
  const availableDepartments = useMemo(() => {
    if (!requests) return [];
    return [
      ...new Set(
        requests.map((item) => item.requester_department).filter(Boolean),
      ),
    ].sort();
  }, [requests]);

  // درخواست‌هایی که امروز جزو بازه‌ی آن‌هاست (برای کارت «امروز»)
  const todayRequests = useMemo(() => {
    if (!todaySourceRequests) return [];
    return todaySourceRequests.filter((item) => isRequestActiveToday(item));
  }, [todaySourceRequests]);

  // با تغییر جست‌وجو/فیلترها/سایت به صفحه‌ی اول برمی‌گردد تا کاربر روی صفحه‌ای بدون ردیف نماند
  useEffect(() => {
    setPage(0);
  }, [
    debouncedSearch,
    statusFilter,
    typeFilter,
    departmentFilter,
    dateFrom,
    dateTo,
    siteId,
  ]);

  const [marks,setMarks]=useState([]);
  const [refreshMarks,setRefreshMarks]=useState(0);
  const markCode=debouncedSearch.replace(/[۰-۹]/g,c=>"۰۱۲۳۴۵۶۷۸۹".indexOf(c));
  useEffect(()=>{
    let active=true;
    setMarks([]);
    if(!canEdit||!siteId||!/^\d+$/.test(markCode)||statusFilter||departmentFilter)return;
    const {jy,jm}=gregorianToJalali(dateFrom||dateTo||new Date());
    const month=jy*100+jm;
    listAttendanceMarks(month,siteId,markCode).then(data=>{
      if(!active)return;
      const entries=data.items.filter(r=>r.action && (!typeFilter || types.some(t=>t.id===Number(typeFilter)&&t.card_no===r.card))
        && (!dateFrom || r.day>=jalaliNumber(dateFrom)) && (!dateTo || r.day<=jalaliNumber(dateTo)));
      setMarks(entries.map(r=>({...r,siteId,code:markCode,month,options:data.options,independent:true,type_title:r.title})));
    }).catch(e=>{if(active && e.response?.status!==404)setError("دریافت ثبت‌های مستقل تردد ممکن نشد.");});
    return ()=>{active=false;};
  },[siteId,canEdit,markCode,dateFrom,dateTo,statusFilter,departmentFilter,typeFilter,types,refreshMarks]);
  function jalaliNumber(value){
    const {jy,jm,jd}=gregorianToJalali(value);
    return jy*10000+jm*100+jd;
  }
  async function correctMark(item,card){
    if(item.siteId!==siteId || item.code!==markCode || busy)return;
    const reason=window.prompt("دلیل تغییر نوع ثبت را وارد کنید. تاریخ و ساعت تردد حفظ می‌شود.");
    if(!reason?.trim())return;
    setBusy(true);setError("");
    try{
      await changeAttendanceMark({month:item.month,proof:item.proof,note:reason.trim(),duration:item.duration,card:Number(card)},siteId,item.code);
      setToast("نوع ثبت تغییر کرد.");setRefreshMarks(v=>v+1);load();
    }catch(e){setError(e.response?.data?.detail||"ویرایش ثبت ممکن نشد.");}
    finally{setBusy(false);}
  }
  // ردیف‌های جدول: جست‌وجوی متنی سمت سرور اعمال شده؛ این‌جا فقط مرتب‌سازی
  const visibleRequests = useMemo(() => {
    if (!requests) return [];
    // ستون‌های تاریخ به‌صورت عددی (timestamp) و بقیه به‌صورت رشته مقایسه می‌شوند
    const sorted = [...marks,...requests].sort((a, b) => {
      let av = a[sortField];
      let bv = b[sortField];
      if (sortField === "start_date" || sortField === "submitted_at") {
        av = av ? new Date(av).getTime() : 0;
        bv = bv ? new Date(bv).getTime() : 0;
      } else {
        av = (av ?? "").toString();
        bv = (bv ?? "").toString();
      }
      if (av < bv) return sortDir === "asc" ? -1 : 1;
      if (av > bv) return sortDir === "asc" ? 1 : -1;
      return 0;
    });
    return sorted;
  }, [requests, marks, sortField, sortDir]);

  return (
    <Box>
      {edit && <Dialog open fullWidth maxWidth="sm" onClose={busy?undefined:()=>setEdit(null)}>
        <DialogTitle>تأیید ویرایش درخواست</DialogTitle>
        <DialogContent><Stack spacing={2} sx={{pt:1}}>
          <Typography>{edit.item.requester_name} · {edit.item.type_title} · {rangeLabel(edit.item)}</Typography>
          {busy && <CircularProgress size={22} />}
          {<Typography sx={{overflowWrap:"anywhere"}}>{
            "is_final_approved" in edit.payload
              ? "وضعیت جدید " + (edit.payload.is_final_approved == null ? "در حال بررسی" : edit.payload.is_final_approved ? "تأیید شده" : "رد شده")
              : edit.payload.leave_type_id ? "نوع جدید " + (types.find(t=>t.id===edit.payload.leave_type_id)?.title || "—")
              : edit.payload.start_date ? "زمان جدید " + rangeLabel({...edit.item,...edit.payload})
              : "متن جدید " + (edit.payload.manager_idea || edit.payload.description || "—")
          }</Typography>}
          {<Typography>اثر قبلی فقط در صورت احراز مالکیت پرتال و نبود تغییر دستی اصلاح می‌شود.</Typography>}
          {<TextField autoFocus required multiline minRows={2} inputProps={{maxLength:500}}
            label="دلیل تغییر" value={reason} onChange={e=>setReason(e.target.value)}/>}
          {editError && <LeaveConflict message={editError}/>}
        </Stack></DialogContent>
        <DialogActions><Button disabled={busy} onClick={()=>setEdit(null)}>بازگشت</Button>
          {<Button variant="contained" disabled={busy||!reason.trim()} onClick={confirmEdit}>ثبت تغییرات</Button>}
        </DialogActions>
      </Dialog>}
      <BackLink to="/access" label="بازگشت" />
      <Typography variant="h5" fontWeight={700} sx={{ mb: 2 }}>
        درخواست‌های مرخصی/ماموریت
      </Typography>

      {/* نوار فیلتر: سایت، جست‌وجو، وضعیت، نوع، واحد و دکمه‌ی خروجی Excel */}
      <Stack
        direction={{ xs: "column", sm: "row" }}
        spacing={1.5}
        alignItems={{ xs: "stretch", sm: "flex-end" }}
        flexWrap="wrap"
        useFlexGap
        sx={{ mb: 2 }}
      >
        <TextField
          select
          size="small"
          label="سایت"
          value={siteId}
          onChange={(e) => setSiteId(e.target.value)}
          sx={{ minWidth: 240 }}
        >
          {sites.map((site) => (
            <MenuItem key={site.id} value={site.id}>
              {site.name}
            </MenuItem>
          ))}
        </TextField>
        <SearchField
          value={search}
          onChange={setSearch}
          placeholder="جست‌وجوی نام، کد پرسنلی، نوع یا توضیح…"
          size="small"
          fullWidth={false}
          sx={{ minWidth: 260, flexGrow: 1 }}
        />
        <TextField
          select
          size="small"
          label="وضعیت"
          value={statusFilter}
          onChange={(e) => setStatusFilter(e.target.value)}
          sx={{ minWidth: 160 }}
        >
          <MenuItem value="">همه</MenuItem>
          {/* گزینه‌ی «در حال بررسی» برای همه هست؛ محدودیت نقش محدود به نوع فقط شامل انواع ساعتی است و سمت سرور اعمال می‌شود */}
          <MenuItem value="pending">در حال بررسی</MenuItem>
          <MenuItem value="approved">تائید شده</MenuItem>
          <MenuItem value="rejected">رد شده</MenuItem>
          <MenuItem value="cancelled">ابطال شده</MenuItem>
        </TextField>
        <TextField
          select
          size="small"
          label="نوع درخواست"
          value={typeFilter}
          onChange={(e) => setTypeFilter(e.target.value)}
          sx={{ minWidth: 200 }}
        >
          <MenuItem value="">همه</MenuItem>
          {types.map((t) => (
            <MenuItem key={t.id} value={t.id}>
              {t.title}
            </MenuItem>
          ))}
        </TextField>
        <TextField
          select
          size="small"
          label="واحد"
          value={departmentFilter}
          onChange={(e) => setDepartmentFilter(e.target.value)}
          sx={{ minWidth: 180 }}
        >
          <MenuItem value="">همه</MenuItem>
          {availableDepartments.map((d) => (
            <MenuItem key={d} value={d}>
              {d}
            </MenuItem>
          ))}
        </TextField>
        {!isTypeRestricted && (
          <Button
            variant="outlined"
            startIcon={<FileDownloadOutlinedIcon />}
            onClick={handleExport}
            disabled={isExporting || !siteId}
            sx={{ height: 40, whiteSpace: "nowrap" }}
          >
            {isExporting ? "در حال آماده‌سازی..." : "خروجی Excel"}
          </Button>
        )}
      </Stack>


      {error && (
        <Alert severity="error" sx={{ mb: 2 }}>
          {error}
        </Alert>
      )}

      {/* کارت «امروز»: همیشه نمایش داده می‌شود، در حالت خالی با پیام روشن */}
      {todaySourceRequests !== null && (
        <Card
          variant="outlined"
          sx={{ mb: 3, p: 2, borderColor: "primary.main", borderWidth: 2 }}
        >
          <Typography variant="h6" fontWeight={700} sx={{ mb: 1.5 }}>
            درخواست‌های مرخصی و ماموریت امروز ({todayRequests.length})
          </Typography>
          {todayRequests.length === 0 ? (
            <Typography variant="body2" color="text.secondary">
              {isTypeRestricted
                ? "برای امروز درخواست تأیید یا رد شده‌ای وجود ندارد."
                : "برای امروز درخواستی وجود ندارد."}
            </Typography>
          ) : (
            <TableContainer>
              {/* موبایل بدون اسکرول افقی: واحد و زمان ثبت زیر نام، بازه زیر نوع، زمان تأیید/رد زیر وضعیت */}
              <Table size="small" sx={compactTableSx}>
                <TableHead>
                  <TableRow>
                    <TableCell>نام و نام خانوادگی</TableCell>
                    <TableCell sx={hideXs}>واحد</TableCell>
                    <TableCell>نوع درخواست</TableCell>
                    <TableCell sx={hideXs}>بازه زمانی</TableCell>
                    <TableCell sx={hideXs}>زمان ثبت</TableCell>
                    <TableCell>وضعیت</TableCell>
                    <TableCell sx={hideXs}>زمان تأیید/رد</TableCell>
                  </TableRow>
                </TableHead>
                <TableBody>
                  {todayRequests.map((item) => (
                    <TableRow key={[siteId, item.request_id, item.edit_stamp].join("-")}>
                      <TableCell>
                        {item.requester_name || item.emp_no}
                        <Typography variant="caption" color="text.secondary" sx={onlyXs}>
                          {item.requester_department || "—"}
                          <br />
                          ثبت: {faDateTime(item.submitted_at)}
                        </Typography>
                      </TableCell>
                      <TableCell sx={hideXs}>{item.requester_department || "—"}</TableCell>
                      <TableCell>
                        {item.type_title || "—"}
                        <Typography variant="caption" color="text.secondary" sx={onlyXs}>
                          {rangeLabel(item)}
                        </Typography>
                      </TableCell>
                      <TableCell sx={hideXs}>{rangeLabel(item)}</TableCell>
                      <TableCell sx={{ ...hideXs, whiteSpace: "nowrap" }}>{faDateTime(item.submitted_at)}</TableCell>
                      <TableCell>
                        <Chip
                          size="small"
                          color={STATUS_COLORS[item.status]}
                          label={statusChipLabel(item)}
                        />
                        {approverLabel(item) && (
                          <Typography variant="caption" color="text.secondary" display="block" sx={{ mt: 0.5 }}>
                            {approverLabel(item)}
                          </Typography>
                        )}
                        {item.status !== "pending" && item.approved_at && (
                          <Typography variant="caption" color="text.secondary" sx={onlyXs}>
                            {faDateTime(item.approved_at)}
                          </Typography>
                        )}
                      </TableCell>
                      <TableCell sx={{ ...hideXs, whiteSpace: "nowrap" }}>
                        {item.status !== "pending" ? faDateTime(item.approved_at) : "—"}
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </TableContainer>
          )}
        </Card>
      )}

      {/* پیام نبودن درخواست */}
      {requests !== null && visibleRequests.length === 0 && (
        <Typography variant="body2" color="text.secondary">
          هیچ درخواستی برای این سایت یافت نشد.
        </Typography>
      )}

      {/* جدول اصلی با سرستون‌های قابل مرتب‌سازی، سلول‌های قابل ویرایش درجا (با مجوز) و صفحه‌بندی */}
      {requests !== null && visibleRequests.length > 0 && (
        <TableContainer component={Card} variant="outlined">
          <Table size="small" sx={compactTableSx}>
            <TableHead>
              <TableRow>
                <TableCell>
                  <TableSortLabel
                    active={sortField === "requester_name"}
                    direction={sortField === "requester_name" ? sortDir : "asc"}
                    onClick={() => handleSort("requester_name")}
                  >
                    نام و نام خانوادگی
                  </TableSortLabel>
                </TableCell>
                <TableCell>واحد</TableCell>
                <TableCell>
                  <TableSortLabel
                    active={sortField === "type_title"}
                    direction={sortField === "type_title" ? sortDir : "asc"}
                    onClick={() => handleSort("type_title")}
                  >
                    نوع درخواست
                  </TableSortLabel>
                </TableCell>
                <TableCell>توضیحات</TableCell>
                <TableCell>
                  <TableSortLabel
                    active={sortField === "submitted_at"}
                    direction={sortField === "submitted_at" ? sortDir : "asc"}
                    onClick={() => handleSort("submitted_at")}
                  >
                    تاریخ و ساعت ثبت
                  </TableSortLabel>
                </TableCell>
                <TableCell>
                  <TableSortLabel
                    active={sortField === "start_date"}
                    direction={sortField === "start_date" ? sortDir : "asc"}
                    onClick={() => handleSort("start_date")}
                  >
                    تاریخ مرخصی/ماموریت
                  </TableSortLabel>
                </TableCell>
                <TableCell>مدت</TableCell>
                <TableCell>
                  <TableSortLabel
                    active={sortField === "status"}
                    direction={sortField === "status" ? sortDir : "asc"}
                    onClick={() => handleSort("status")}
                  >
                    وضعیت
                  </TableSortLabel>
                </TableCell>
                <TableCell>نظر تأییدکننده</TableCell>
                {canEdit && <TableCell>حذف</TableCell>}
              </TableRow>
            </TableHead>
            <TableBody>
              {visibleRequests
                .slice(page * rowsPerPage, page * rowsPerPage + rowsPerPage)
                .map((item) => item.independent ? (
                  <TableRow key={item.proof}>
                    <TableCell>{item.code}</TableCell><TableCell>—</TableCell>
                    <TableCell><EditableSelect value={item.card}
                      options={item.options.map(o=>({value:o.card,label:o.title}))}
                      renderValue={()=>item.title} onSave={v=>correctMark(item,v)}/></TableCell>
                    <TableCell>ثبت مستقیم تردد</TableCell><TableCell>—</TableCell>
                    <TableCell>{String(item.day).replace(/(....)(..)(..)/,"$1/$2/$3")} · {compactTimeToString(item.time)}</TableCell>
                    <TableCell>{item.duration?compactTimeToString(item.duration):"—"}</TableCell>
                    <TableCell>ثبت شده</TableCell><TableCell>—</TableCell>{canEdit&&<TableCell>—</TableCell>}
                  </TableRow>
                ) : (
                  <TableRow key={[siteId, item.request_id, item.edit_stamp].join("-")}>
                    <TableCell>{item.requester_name || item.emp_no}</TableCell>
                    <TableCell>{item.requester_department || "—"}</TableCell>
                    <TableCell>
                      {canEdit && item.can_edit !== false && types.length > 0 ? (
                        <EditableSelect
                          value={item.type_id || ""}
                          options={types.map((t) => ({
                            value: t.id,
                            label: t.title,
                          }))}
                          renderValue={() => item.type_title || "—"}
                          onSave={(v) =>
                            handleFieldSave(item.request_id, {
                              leave_type_id: v,
                            })
                          }
                        />
                      ) : (
                        item.type_title || "—"
                      )}
                    </TableCell>
                    <TableCell>
                      {canEdit && item.can_edit !== false ? (
                        <EditableText
                          value={item.description}
                          multiline
                          onSave={(v) =>
                            handleFieldSave(item.request_id, { description: v })
                          }
                        />
                      ) : (
                        item.description || "—"
                      )}
                      {/* مبدأ/مقصد ماموریت زیر توضیحات */}
                      {item.is_mission && (item.source || item.destination) && (
                        <Typography variant="caption" color="text.secondary" display="block" sx={{ mt: 0.5 }}>
                          {item.source ? `مبدأ: ${item.source}` : ""}
                          {item.source && item.destination ? " — " : ""}
                          {item.destination ? `مقصد: ${item.destination}` : ""}
                        </Typography>
                      )}
                    </TableCell>
                    <TableCell sx={{ whiteSpace: "nowrap" }}>{faDateTime(item.submitted_at)}</TableCell>
                    <TableCell>
                      {canEdit && item.can_edit !== false ? (
                        <EditableTimeRange
                          item={item}
                          onSave={(payload) =>
                            handleFieldSave(item.request_id, payload)
                          }
                        />
                      ) : (
                        rangeLabel(item)
                      )}
                    </TableCell>
                    <TableCell>{formatDuration(item)}</TableCell>
                    <TableCell>
                      {/* وضعیت: قابل تغییر با مجوز، به جز ابطال‌شده که در کاراوب ثبت شده و از پرتال قابل تغییر نیست */}
                      {canEdit && item.can_edit !== false && item.status !== "cancelled" ? (
                        <EditableSelect
                          value={item.status}
                          options={STATUS_OPTIONS}
                          renderValue={(v) => (
                            <Chip
                              size="small"
                              color={STATUS_COLORS[v]}
                              label={statusChipLabel(item)}
                            />
                          )}
                          onSave={(v) =>
                            handleFieldSave(item.request_id, {
                              is_final_approved:
                                v === "approved"
                                  ? true
                                  : v === "rejected"
                                    ? false
                                    : null,
                            })
                          }
                        />
                      ) : (
                        <Chip
                          size="small"
                          color={STATUS_COLORS[item.status]}
                          label={statusChipLabel(item)}
                        />
                      )}
                      {/* تأییدکننده زیر وضعیت: در انتظار = تأییدکننده‌ی فعلی، بررسی‌شده = تصمیم‌گیرنده */}
                      {approverLabel(item) && (
                        <Typography variant="caption" color="text.secondary" display="block" sx={{ mt: 0.5 }}>
                          {approverLabel(item)}
                        </Typography>
                      )}
                      {/* تاریخ و ساعت تأیید/رد زیر وضعیت */}
                      {item.status !== "pending" && item.approved_at && (
                        <Typography variant="caption" color="text.secondary" display="block" sx={{ mt: 0.5, whiteSpace: "nowrap" }}>
                          {faDateTime(item.approved_at)}
                        </Typography>
                      )}
                    </TableCell>
                    <TableCell>
                      {canEdit && item.can_edit !== false ? (
                        <EditableText
                          value={item.manager_idea}
                          multiline
                          onSave={(v) =>
                            handleFieldSave(item.request_id, {
                              manager_idea: v,
                            })
                          }
                        />
                      ) : (
                        item.manager_idea || "—"
                      )}
                    </TableCell>
                    {/* حذف فقط طبق مجوز و وضعیت درخواست */}
                    {canEdit && (
                      <TableCell>
                        <IconButton
                          size="small"
                          color="error"
                          disabled={item.can_delete === false || deletingId === item.request_id}
                          onClick={() => handleDelete(item)}
                          aria-label="حذف"
                        >
                          <DeleteOutlineIcon fontSize="small" />
                        </IconButton>
                      </TableCell>
                    )}
                  </TableRow>
                ))}
            </TableBody>
          </Table>
          <TablePagination
            component="div"
            count={visibleRequests.length}
            page={page}
            onPageChange={(_, newPage) => setPage(newPage)}
            rowsPerPage={rowsPerPage}
            onRowsPerPageChange={(e) => {
              setRowsPerPage(parseInt(e.target.value, 10));
              setPage(0);
            }}
            rowsPerPageOptions={[10, 25, 50, 100]}
            labelRowsPerPage="تعداد در هر صفحه:"
            labelDisplayedRows={({ from, to, count }) =>
              `${from}–${to} از ${count}`
            }
          />
        </TableContainer>
      )}

      {/* فیلتر بازه‌ی تاریخ مرخصی/ماموریت زیر جدول؛ برای نقش محدود به نوع نمایش داده نمی‌شود */}
      {!isTypeRestricted && (
        <Card variant="outlined" sx={{ mt: 2, p: 2, borderRadius: 2 }}>
          <Typography variant="body2" fontWeight={700} sx={{ mb: 1.5 }}>
            فیلتر بر اساس بازه تاریخ مرخصی/ماموریت
          </Typography>
          <Stack
            direction="row"
            spacing={2}
            flexWrap="wrap"
            useFlexGap
            alignItems="center"
          >
            {/* پیش‌فرض هر دو تاریخ خالی است (بدون فیلتر) */}
            <JalaliDateTimePicker
              clearable
              value={dateFrom}
              onChange={setDateFrom}
              label="از تاریخ"
              showTime={false}
            />
            <JalaliDateTimePicker
              clearable
              value={dateTo}
              onChange={setDateTo}
              label="تا تاریخ"
              showTime={false}
            />
            {(dateFrom || dateTo) && (
              <Button
                onClick={() => {
                  setDateFrom(null);
                  setDateTo(null);
                }}
                sx={{ height: 40, whiteSpace: "nowrap" }}
              >
                حذف فیلتر تاریخ
              </Button>
            )}
          </Stack>
        </Card>
      )}

      {/* پیام موفقیت */}
      <Snackbar
        open={Boolean(toast)}
        autoHideDuration={4000}
        onClose={() => setToast("")}
        anchorOrigin={{ vertical: "bottom", horizontal: "center" }}
      >
        <Alert
          severity="success"
          variant="filled"
          onClose={() => setToast("")}
          sx={{ width: "100%" }}
        >
          {toast}
        </Alert>
      </Snackbar>
    </Box>
  );
}
