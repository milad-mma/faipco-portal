import RetentionSettings from "../components/RetentionSettings";
import { useEffect, useState } from "react";
import JalaliCalendarField from "../components/JalaliCalendarField";
import { jalaliToGregorian } from "../utils/jalaliDate";
import { Fragment } from "react";
import PillTabs from "../components/PillTabs";
import {
  Alert,
  Box,
  Chip,
  CircularProgress,
  FormControlLabel,
  Pagination,
  Stack,
  Switch,
  Paper,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
  Typography,
} from "@mui/material";
import { fetchPresenceSessions, fetchWorkConnection } from "../api/attendance";
import EmployeeSearchField from "../components/EmployeeSearchField";
import SiteFilterSelect, { useReportSite, SiteFilterScope } from "../components/SiteFilterSelect";
import { monoFontSx } from "../theme";
import { pageTitle } from "../utils/pageTitle";

const PAGE_SIZE = 50; // تعداد ردیف در هر صفحه

// مدت بر حسب ثانیه را به متن فارسی (ساعت/دقیقه/ثانیه) تبدیل می‌کند؛ null = «—»
function formatDuration(seconds) {
  if (seconds == null) return "—";
  const h = Math.floor(seconds / 3600);
  const m = Math.floor((seconds % 3600) / 60);
  const s = seconds % 60;
  if (h > 0) return `${h} ساعت ${m} دقیقه`;
  if (m > 0) return `${m} دقیقه ${s} ثانیه`;
  return `${s} ثانیه`;
}

// کامپوننت صفحه؛ فیلترها و جدول جلسات حضور را مدیریت می‌کند
export default function PresenceReportPage(props) {
  return <SiteFilterScope permission="attendance.manage_clock_records"><PresenceReportPageContent {...props} /></SiteFilterScope>;
}

function PresenceReportPageContent() {
  const [sessions, setSessions] = useState(null); // جلسات صفحه فعلی؛ null = در حال بارگذاری
  const [refreshError, setRefreshError] = useState(false);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1); // شماره صفحه از ۱
  const [selectedEmployee, setSelectedEmployee] = useState(null); // گزینه‌ی {id, label} از EmployeeSearchField؛ فقط .id برای فیلتر لازم است
  const [selectedSiteId, setSelectedSiteId] = useReportSite();
  const [onlyOnline, setOnlyOnline] = useState(false);
  const [kind, setKind] = useState("app"); // "app" = آنلاین در پرتال، "gps" = آنلاین در محیط کار

  const [shiftDate, setShiftDate] = useState(null);

  // بارگذاری جلسات حضور با فیلترها و صفحه فعلی
  useEffect(() => {
    let current = true;
    setSessions(null);
    let timer;
    async function refresh() {
      try {
        const picked = shiftDate && jalaliToGregorian(...shiftDate.split("/").map(Number));
        const data = await (kind === "app" ? fetchPresenceSessions : fetchWorkConnection)({
          // The picker returns local midnight. UTC conversion could shift the requested day.
          shiftDate: picked && [picked.getFullYear(), picked.getMonth() + 1, picked.getDate()]
            .map(n => String(n).padStart(2, "0")).join("-"),
          page, pageSize: PAGE_SIZE, employeeId: selectedEmployee?.id,
          siteId: selectedSiteId, onlyOnline, kind });
        if (current) {
          setSessions(kind === "app" ? data.items : data.items.map(row => ({
            ...row, clockOffset: Date.parse(data.server_time) - Date.now(),
          })));
          setTotal(data.total);
          setRefreshError(false);
        }
      } catch {
        if (current) setRefreshError(true);
      } finally {
        if (current) timer = setTimeout(refresh, kind === "gps" ? 5000 : 15000);
      }
    }
    refresh();
    return () => { current = false; clearTimeout(timer); };
  }, [page, selectedEmployee, selectedSiteId, onlyOnline, kind, shiftDate]);

  return (
    <Box>
      <Typography variant="h5" fontWeight={700} sx={{ mb: 0.5 }}>
        پرسنل آنلاین
      </Typography>
      <RetentionSettings module="presence" />
      <PillTabs
        tabs={[
          { key: "app", label: "آنلاین در پرتال (همه‌ی پرسنل)" },
          { key: "gps", label: "آنلاین در محیط کار" },
        ]}
        value={kind}
        onChange={(k) => {
          setSessions(null);
          setOnlyOnline(false);
          setKind(k);
          setPage(1);
        }}
        sx={{ mb: 2, maxWidth: 560 }}
      />
      {/* نوار فیلترها؛ تغییر هر فیلتر صفحه را به ۱ برمی‌گرداند */}
      {/* همه‌ی فیلدها small (۴۰px)؛ هم‌ترازی وسط */}
      <Stack
        direction={{ xs: "column", sm: "row" }}
        spacing={1.5}
        alignItems={{ xs: "stretch", sm: "flex-end" }}
        flexWrap="wrap"
        useFlexGap
        sx={{ mb: 3 }}
      >
        <SiteFilterSelect
          value={selectedSiteId}
          permission="attendance.manage_clock_records"
          onChange={(value) => {
            setSelectedSiteId(value);
            setPage(1);
          }}
          size="small"
        />
        {/* فیلتر پرسنل با انتخابگر مشترک (جست‌وجوی سمت سرور) */}
        <EmployeeSearchField
          size="small"
          sx={{ minWidth: 260, flexGrow: 1 }}
          value={selectedEmployee}
          onChange={(value) => {
            setSelectedEmployee(value);
            setPage(1);
          }}
          label="فیلتر بر اساس پرسنل"
        />
        {kind === "gps" && (
          <Box sx={{ minWidth: 210 }}>
            <JalaliCalendarField
              label="تاریخ شروع شیفت" value={shiftDate} disableFuture
              resetLabel="بازگشت به شیفت جاری"
              onChange={(date) => { setShiftDate(date); setOnlyOnline(false); setPage(1); }}
            />
          </Box>
        )}
        <FormControlLabel
          control={
            <Switch
              checked={onlyOnline}
              onChange={(e) => {
                setOnlyOnline(e.target.checked);
                setPage(1);
              }}
            />
          }
          label="فقط کسانی که همین الان آنلاین‌اند"
        />
      </Stack>

      {kind === "gps" && <Alert severity="info" sx={{ mb: 2 }}>
        {shiftDate
          ? `شیفت‌هایی که در تاریخ ${shiftDate.replace(/\d/g, d => "۰۱۲۳۴۵۶۷۸۹"[d])} شروع شده‌اند نمایش داده می‌شوند.`
          : "شیفت‌های جاری و افراد آنلاین در اضافه‌کاری نمایش داده می‌شوند. برای دیدن شیفت‌های قبلی، تاریخ شروع شیفت را انتخاب کنید."}
        {" "}مدت اتصال نشان می‌دهد گوشی در زمان حضور ثبت‌شدهٔ فرد چه مدت به اینترنت وصل بوده است.
      </Alert>}
      {/* جدول جلسات حضور (یا حالت بارگذاری/خالی) و صفحه‌بندی */}
      {refreshError ? <Alert severity="warning">ارتباط با پرتال برقرار نیست. وضعیت حضور پس از اتصال دوباره بررسی می‌شود.</Alert> : sessions === null ? (
        <Box sx={{ display: "flex", justifyContent: "center", py: 6 }}>
          <CircularProgress />
        </Box>
      ) : sessions.length === 0 ? (
        <Alert severity="info">هیچ رکوردی پیدا نشد.</Alert>
      ) : (
        <>
          <TableContainer
            sx={{
              border: "1px solid",
              borderColor: "divider",
              borderRadius: 2,
            }}
          >
            {kind === "gps" ? (
              <WorkTable rows={sessions} liveOnly={onlyOnline} />
            ) : (
            <Table size="small">
              <TableHead>
                <TableRow>
                  <TableCell>پرسنل</TableCell>
                  <TableCell>وضعیت</TableCell>
                  <TableCell>{kind === "app" ? "دستگاه" : "سایت"}</TableCell>
                  {kind === "app" && <TableCell>صفحه</TableCell>}

                  <TableCell>شروع</TableCell>
                  <TableCell>پایان</TableCell>
                  <TableCell>مدت‌زمان</TableCell>
                </TableRow>
              </TableHead>
              <TableBody>
                {sessions.map((s) => (
                  <TableRow key={s.id}>
                    <TableCell>
                      <Typography variant="body2">{s.employee_name}</Typography>
                      <Typography
                        variant="caption"
                        color="text.secondary"
                        sx={monoFontSx}
                      >
                        {s.personnel_code}
                      </Typography>
                    </TableCell>
                    <TableCell>
                      {s.is_online_now ? (
                        <Chip
                          size="small"
                          color="success"
                          label={s.kind === "gps" ? "ارتباط در ۶ دقیقهٔ اخیر" : "الان آنلاین"}
                        />
                      ) : (
                        <Chip
                          size="small"
                          variant="outlined"
                          label={s.kind === "gps" ? "بدون تأیید تازه" : "آفلاین شده"}
                        />
                      )}
                      {s.kind === "gps" && <Typography variant="caption" display="block">آخرین گزارش: {new Date(s.last_seen_at || s.connected_at).toLocaleString("fa-IR")}</Typography>}
                    </TableCell>
                    <TableCell>
                      {(kind === "app" ? s.client : s.matched_site_name) || "—"}
                    </TableCell>
                    {kind === "app" && (
                      <TableCell>
                        {s.current_page ? (
                          <>
                            <Typography variant="body2">
                              {s.is_online_now ? "" : "آخرین: "}
                              {pageTitle(s.current_page)}
                            </Typography>
                            {s.page_seen_at && (
                              <Typography variant="caption" color="text.secondary" sx={monoFontSx}>
                                از {new Date(s.page_seen_at).toLocaleTimeString("fa-IR", { hour: "2-digit", minute: "2-digit" })}
                              </Typography>
                            )}
                          </>
                        ) : (
                          "—"
                        )}
                      </TableCell>
                    )}
                    <TableCell sx={monoFontSx}>
                      {new Date(s.connected_at).toLocaleString("fa-IR")}
                    </TableCell>
                    <TableCell sx={monoFontSx}>
                      {s.disconnected_at
                        ? `${s.source === "background" ? "حدود " : ""}${new Date(s.disconnected_at).toLocaleString("fa-IR")}`
                        : "—"}
                    </TableCell>
                    <TableCell sx={monoFontSx}>
                      {s.disconnected_at
                        ? `${s.source === "background" ? "حداقل " : ""}${formatDuration(s.duration_seconds)}`
                        : s.source === "background" ? formatDuration(Math.max(0, Math.round((new Date(s.last_seen_at || s.connected_at) - new Date(s.connected_at)) / 1000))) : `${formatDuration(Math.max(0, Math.round((Date.now() - new Date(s.connected_at).getTime()) / 1000)))} تا الان`}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
            )}
          </TableContainer>

          {total > PAGE_SIZE && (
            <Stack alignItems="center" sx={{ mt: 3 }}>
              <Pagination
                count={Math.ceil(total / PAGE_SIZE)}
                page={page}
                onChange={(_, value) => setPage(value)}
                color="primary"
              />
            </Stack>
          )}
        </>
      )}

    </Box>
  );
}

function workTime(value) {
  return new Date(value).toLocaleTimeString("fa-IR", { timeZone: "Asia/Tehran", hour12: false });
}
function workStamp(value) {
  return new Date(value).toLocaleString("fa-IR", { timeZone: "Asia/Tehran", hour12: false });
}
function durationText(seconds) {
  return [Math.floor(seconds / 3600), Math.floor(seconds / 60) % 60, seconds % 60]
    .map(v => String(v).padStart(2, "0")).join(":");
}

function WorkTable({ rows, liveOnly }) {
  const [expanded, setExpanded] = useState(null);
  const [now, setNow] = useState(Date.now);
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, []);
  return <Table size="small">
    <TableHead><TableRow>
      {["پرسنل", "وضعیت", "شروع اتصال فعلی", "مدت اتصال فعلی", "مجموع شیفت", "آخرین تأیید"].map(label =>
        <TableCell key={label} sx={{ whiteSpace: "nowrap" }}>{label}</TableCell>)}
    </TableRow></TableHead>
    <TableBody>{rows.map(row => {
      const current = row.intervals[0];
      const clock = now + row.clockOffset;
      const age = Math.max(0, clock - Date.parse(current.end));
      const ended = current.ended || clock >= Date.parse(current.presence_until ?? current.shift_end);
      const live = !ended && row.is_online_now && age < 45000;
      if (liveOnly && !live) return null;
      const extra = live ? Math.floor(age / 1000) : 0;
      const open = expanded === row.id;
      const toggle = () => setExpanded(open ? null : row.id);
      return <Fragment key={row.id}>
        <TableRow hover selected={open} tabIndex={0} aria-expanded={open}
          onClick={toggle} onKeyDown={e => {
            if (e.key === "Enter" || e.key === " ") { e.preventDefault(); toggle(); }
          }} sx={{ cursor: "pointer", "& td": { whiteSpace: "nowrap" } }}>
          <TableCell>{open ? "▴" : "▾"} {row.employee_name}
            <Typography variant="caption" color="text.secondary" display="block">{row.personnel_code}</Typography>
          </TableCell>
          <TableCell><Chip size="small" color={live ? "success" : ended ? "default" : "warning"}
            label={live ? "آنلاین" : ended ? "پایان اتصال" : "بدون تأیید تازه"} /></TableCell>
          <TableCell>{live ? workTime(current.start) : "—"}</TableCell>
          <TableCell sx={monoFontSx}><bdi dir="ltr">{live ? durationText(current.seconds + extra) : "—"}</bdi></TableCell>
          <TableCell sx={monoFontSx}><bdi dir="ltr">{durationText(row.duration_seconds + extra)}</bdi></TableCell>
          <TableCell>{workStamp(current.end)}</TableCell>
        </TableRow>
        {open && <TableRow><TableCell colSpan={6} sx={{ p: 2 }}>
          <Paper variant="outlined" sx={{ p: 1.5 }}>
            <Typography fontWeight={700}>جزئیات اتصال‌های {row.employee_name}</Typography>
            <Table size="small">
              <TableHead><TableRow><TableCell>شروع اتصال</TableCell><TableCell>پایان یا آخرین تأیید</TableCell><TableCell>مدت اتصال</TableCell></TableRow></TableHead>
              <TableBody>{row.intervals.map((part, i) =>
                <TableRow key={part.start}>
                  <TableCell>{workStamp(part.start)}</TableCell>
                  <TableCell>{!i && live ? "ادامه دارد" : workStamp(part.end) + (part.ended ? "" : " (آخرین تأیید)")}</TableCell>
                  <TableCell sx={monoFontSx}><bdi dir="ltr">{durationText(part.seconds + (i === 0 ? extra : 0))}</bdi></TableCell>
                </TableRow>)}</TableBody>
            </Table>
            <Typography variant="caption" color="text.secondary">
              شمارندهٔ زنده تا دریافت تأیید بعدی تخمینی است. در صورت قطع گزارش، فقط زمان تأییدشده محاسبه می‌شود.
            </Typography>
          </Paper>
        </TableCell></TableRow>}
      </Fragment>;
    })}</TableBody>
  </Table>;
}
