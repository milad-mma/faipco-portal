import { useEffect, useState } from "react";
import JalaliDateTimePicker from "../components/JalaliDateTimePicker";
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
  Button,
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
import SiteFilterSelect from "../components/SiteFilterSelect";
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
export default function PresenceReportPage() {
  const [sessions, setSessions] = useState(null); // جلسات صفحه فعلی؛ null = در حال بارگذاری
  const [refreshError, setRefreshError] = useState(false);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1); // شماره صفحه از ۱
  const [selectedEmployee, setSelectedEmployee] = useState(null); // گزینه‌ی {id, label} از EmployeeSearchField؛ فقط .id برای فیلتر لازم است
  const [selectedSiteId, setSelectedSiteId] = useState(null);
  const [onlyOnline, setOnlyOnline] = useState(false);
  const [kind, setKind] = useState("app"); // "app" = آنلاین در پرتال، "gps" = آنلاین در محیط کار

  const [shiftDate, setShiftDate] = useState(null);
  const [pickerKey, setPickerKey] = useState(0);
  // بارگذاری جلسات حضور با فیلترها و صفحه فعلی
  useEffect(() => {
    let current = true;
    setSessions(null);
    let timer;
    async function refresh() {
      try {
        const data = await (kind === "app" ? fetchPresenceSessions : fetchWorkConnection)({
          // The picker returns local midnight. UTC conversion could shift the requested day.
          shiftDate: shiftDate && [shiftDate.getFullYear(), shiftDate.getMonth() + 1, shiftDate.getDate()]
            .map(n => String(n).padStart(2, "0")).join("-"),
          page, pageSize: PAGE_SIZE, employeeId: selectedEmployee?.id,
          siteId: selectedSiteId, onlyOnline, kind });
        if (current) {
          setSessions(data.items);
          setTotal(data.total);
          setRefreshError(false);
        }
      } catch {
        if (current) setRefreshError(true);
      } finally {
        if (current) timer = setTimeout(refresh, 15000);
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
          <Stack direction="row" spacing={1} useFlexGap flexWrap="wrap" alignItems="flex-end">
            <JalaliDateTimePicker
              key={pickerKey}
              clearable
              label="تاریخ شروع شیفت"
              value={shiftDate}
              onChange={(date) => { setShiftDate(date); setPage(1); }}
            />
            <Button onClick={() => {
              setShiftDate(null);
              setPickerKey(k => k + 1);
              setOnlyOnline(false);
              setPage(1);
            }}>بازگشت به شیفت‌های جاری</Button>
          </Stack>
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
          label={kind === "gps" ? "فقط ارتباط‌های تأییدشده در ۶ دقیقهٔ اخیر" : "فقط کسانی که همین الان آنلاین‌اند"}
        />
      </Stack>

      {kind === "gps" && <Alert severity="info" sx={{ mb: 2 }}>
        {shiftDate
          ? `شیفت‌هایی که در تاریخ ${shiftDate.toLocaleDateString("fa-IR")} شروع شده‌اند نمایش داده می‌شوند.`
          : "شیفت‌هایی که هنوز تمام نشده‌اند نمایش داده می‌شوند. برای دیدن شیفت‌های قبلی، تاریخ شروع شیفت را انتخاب کنید."}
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
              <Table size="small">
                <TableHead><TableRow>
                  <TableCell>پرسنل</TableCell><TableCell>کد پرسنلی</TableCell>
                  <TableCell>مدت اتصال (ساعت، دقیقه، ثانیه)</TableCell><TableCell>آخرین اتصال تأییدشده</TableCell>
                </TableRow></TableHead>
                <TableBody>{sessions.map((s) => {
                  const n = s.duration_seconds;
                  const duration = [Math.floor(n / 3600), Math.floor(n / 60) % 60, n % 60]
                    .map(v => String(v).padStart(2, "0")).join(":");
                  return <TableRow key={s.id}>
                    <TableCell>{s.employee_name}</TableCell><TableCell>{s.personnel_code}</TableCell>
                    <TableCell sx={monoFontSx}><bdi dir="ltr">{duration}</bdi></TableCell>
                    <TableCell>{new Date(s.last_seen_at).toLocaleString("fa-IR", { timeZone: "Asia/Tehran" })}</TableCell>
                  </TableRow>;
                })}</TableBody>
              </Table>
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
