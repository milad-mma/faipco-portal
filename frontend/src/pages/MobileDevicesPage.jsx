import { ReleaseNotesField } from "../components/AndroidReleaseNotes";
import RetentionSettings from "../components/RetentionSettings";
/**
 * پنل «اپ اندروید» (docs/android-app.md):
 * - گوشی‌ها: خلاصه، فهرست گوشی‌های متصل با مشکلات، ابطال (mobile.devices، سایت‌محور)
 * - ورود/خروج خودکار: رویدادهای Geofencing با نتیجه‌ی پردازش
 * - معافیت‌ها: پرسنل معاف از پیش‌نیاز اپ
 * - تنظیمات و نسخه‌ها: پارامترهای Geofencing و بارگذاری APK (system.mobile_app)
 */
import { useCallback, useEffect, useRef, useState } from "react";
import {
  Alert,
  Box,
  Button,
  Card,
  Chip,
  CircularProgress,
  Divider,
  FormControlLabel,
  Grid,
  LinearProgress,
  MenuItem,
  Stack,
  Switch,
  Tab,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TablePagination,
  TableRow,
  Tabs,
  TextField,
  Tooltip,
  Typography,
} from "@mui/material";
import RefreshIcon from "@mui/icons-material/Refresh";
import SaveOutlinedIcon from "@mui/icons-material/SaveOutlined";
import UploadFileOutlinedIcon from "@mui/icons-material/UploadFileOutlined";
import DeleteOutlineIcon from "@mui/icons-material/DeleteOutline";
import { useAuth } from "../context/AuthContext";
import SiteFilterSelect, { useReportSite, SiteFilterScope } from "../components/SiteFilterSelect";
import EmployeePicker from "../components/EmployeePicker";
import SearchField from "../components/SearchField";
import useDebounced from "../hooks/useDebounced";
import {
  addExemption,
  deleteExemption,
  deleteRelease,
  fetchExemptions,
  fetchGeofenceEvents,
  fetchMobileDevices,
  fetchMobileLabels,
  fetchMobileSettings,
  fetchMobileSummary,
  fetchReleases,
  revokeMobileDevice,
  saveMobileSettings,
  uploadRelease,
} from "../api/mobile";
import { normalizeSearchText } from "../utils/searchText";
import { monoFontSx } from "../theme";

const faDateTime = (iso) =>
  iso
    ? new Date(iso).toLocaleString("fa-IR", {
        dateStyle: "short",
        timeStyle: "short",
      })
    : "—";
const fa = (n) =>
  n === null || n === undefined ? "—" : Number(n).toLocaleString("fa-IR");

function errorText(err, fallback) {
  const detail = err?.response?.data?.detail;
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail))
    return detail
      .map((d) => String(d.msg || "").replace(/^Value error, /, ""))
      .join("، ");
  return fallback;
}

export default function MobileDevicesPage() {
  const { user } = useAuth();
  const [tab, setTab] = useState(0);
  const [labels, setLabels] = useState({
    issues: {},
    blocking: [],
    event_status: {},
  });
  useEffect(() => {
    fetchMobileLabels()
      .then(setLabels)
      .catch(() => {});
  }, []);
  const canDevices = user?.can_manage_mobile_devices;
  const canApp = user?.can_manage_mobile_app;
  const tabs = [
    canDevices && { key: "devices", label: "گوشی‌ها" },
    canDevices && { key: "events", label: "ورود/خروج خودکار" },
    canDevices && { key: "exemptions", label: "معافیت‌ها" },
    canApp && { key: "settings", label: "تنظیمات و نسخه‌ها" },
  ].filter(Boolean);
  const current = tabs[Math.min(tab, tabs.length - 1)]?.key;

  return (
    <Box sx={{ maxWidth: 1150, mx: "auto" }}>
      <Typography variant="h5" fontWeight={700} sx={{ mb: 0.5 }}>
        اپ اندروید
      </Typography>
      <Tabs
        value={Math.min(tab, tabs.length - 1)}
        onChange={(_, v) => setTab(v)}
        variant="scrollable"
        sx={{ mb: 2, borderBottom: 1, borderColor: "divider" }}
      >
        {tabs.map((t) => (
          <Tab key={t.key} label={t.label} />
        ))}
      </Tabs>
      {current === "devices" && <DevicesTab />}
      {current === "events" && <EventsTab labels={labels} />}
      {current === "exemptions" && <ExemptionsTab />}
      {current === "settings" && <RetentionSettings module="android" />}
      {current === "settings" && <SettingsTab />}
    </Box>
  );
}

// ---------------------------------------------------------------- گوشی‌ها

function StatTile({ label, value, tone, active, onClick }) {
  return (
    <Card component="button" type="button" aria-pressed={active} onClick={onClick} variant="outlined"
      sx={{ p: 2, borderRadius: 2, height: "100%", width: "100%", cursor: "pointer",
        textAlign: "start", borderColor: active ? "primary.main" : "divider",
        bgcolor: active ? "action.selected" : "background.paper", "&:hover": { bgcolor: "action.hover" } }}>
      <Typography variant="caption" color="text.secondary">
        {label}
      </Typography>
      <Typography
        variant="h5"
        fontWeight={800}
        color={tone ? `${tone}.main` : "text.primary"}
      >
        {fa(value)}
      </Typography>
    </Card>
  );
}

const DEVICE_STATUS = [
  ["installed", "نصب‌های تأییدشده", "success"],
  ["stale", "متصل بدون گزارش تازه", "warning"],
  ["no_install_record", "بدون سابقهٔ ثبت اپ"],
  ["healthy", "متصل به حساب"],
  ["unhealthy", "بدون اتصال معتبر", "warning"],
  ["incomplete", "دسترسی الزامی ناقص", "warning"],
  ["outdated", "نیازمند به‌روزرسانی", "warning"],
  ["iphone", "آخرین نشست موبایلی با آیفون"],
  ["exempt", "معاف از الزام اپ"],
];

function DevicesTab(props) {
  return <SiteFilterScope permission="mobile.devices"><DevicesTabContent {...props} /></SiteFilterScope>;
}

function DevicesTabContent() {
  const [siteId, setSiteId] = useReportSite();
  const [searchInput, setSearchInput] = useState("");
  const search = useDebounced(searchInput.trim());
  const [health, setHealth] = useState("");
  const [includeRevoked, setIncludeRevoked] = useState(false);
  const [summary, setSummary] = useState(null);
  const [devices, setDevices] = useState(null);
  const [error, setError] = useState("");
  const [page, setPage] = useState(0);

  const generation = useRef(0);
  const load = useCallback(async () => {
    const request = ++generation.current;
    setError("");
    try {
      const [s, d] = await Promise.all([
        fetchMobileSummary(siteId, search),
        fetchMobileDevices({ siteId, search, health, includeRevoked }),
      ]);
      if (request !== generation.current) return;
      setSummary(s);
      setDevices(d);
      setPage(0);
    } catch (err) {
      if (request === generation.current) setError(errorText(err, "دریافت فهرست گوشی‌ها ناموفق بود."));
    }
  }, [siteId, search, health, includeRevoked]);

  useEffect(() => {
    load();
    return () => { generation.current += 1; };
  }, [load]);

  async function handleRevoke(d) {
    if (
      !window.confirm(
        `گوشی ${d.employee_name || ""} باطل شود؟ کاربر باید دوباره از داخل اپ «فعال‌سازی» کند.`,
      )
    )
      return;
    try {
      await revokeMobileDevice(d.id);
      load();
    } catch (err) {
      setError(errorText(err, "ابطال ناموفق بود."));
    }
  }


  const rowsPerPage = 50;

  return (
    <Stack spacing={2}>
      <Grid container spacing={1.5}>
        <Grid item xs={6} md={3}>
          <StatTile label="پرسنل فعال" value={summary?.active_employees} active={!health} onClick={() => setHealth("")} />
        </Grid>
        {DEVICE_STATUS.map(([key, label, tone]) => (
          <Grid item xs={6} md={3} key={key}>
            <StatTile label={label} value={summary?.[key]} tone={tone} active={key === health} onClick={() => setHealth(key === health ? "" : key)} />
          </Grid>
        ))}
        <Grid item xs={6} md={3}>
          <Card
            variant="outlined"
            sx={{ p: 2, borderRadius: 2, height: "100%" }}
          >
            <Typography variant="caption" color="text.secondary">
              آخرین نسخه‌ی اپ
            </Typography>
            <Typography variant="h6" fontWeight={800}>
              {summary?.latest_release
                ? summary.latest_release.version_name
                : "منتشر نشده"}
            </Typography>
          </Card>
        </Grid>
      </Grid>

      <Typography variant="body2" color="text.secondary">
        هر نفر فقط با آخرین نصب ثبت‌شده شمرده می‌شود. نصب تأییدشده یعنی اتصال معتبر به حساب همراه با گزارش گوشی در {fa(summary?.stale_days ?? 3)} روز اخیر.
        نبود گزارش می‌تواند به دلیل حذف اپ، خاموشی گوشی یا محدودیت پس‌زمینه باشد. گروه‌ها هم‌پوشانی دارند.
      </Typography>
      {summary?.installed > 0 && <Stack direction="row" spacing={1} flexWrap="wrap" useFlexGap alignItems="center">
        <Typography variant="body2">نسخه‌های تأییدشده</Typography>
        {Object.entries(summary.versions || {}).map(([version, n]) => (
          <Chip key={version} variant="outlined" label={`${version} · ${fa(n)} نفر · ${fa(Math.round(100*n/summary.installed))}٪`} />
        ))}
      </Stack>}
      <Stack
        direction={{ xs: "column", sm: "row" }}
        spacing={1.5}
        alignItems={{ xs: "stretch", sm: "flex-end" }}
        flexWrap="wrap"
        useFlexGap
      >
        <SiteFilterSelect
          value={siteId}
          onChange={setSiteId}
          permission="mobile.devices"
          size="small"
        />
        <SearchField
          placeholder="جست‌وجوی نام، کد پرسنلی یا مدل…"
          value={searchInput}
          onChange={setSearchInput}
          size="small"
          fullWidth={false}
          sx={{ minWidth: 260, flexGrow: 1 }}
        />
        <TextField
          select
          size="small"
          label="وضعیت"
          value={health}
          onChange={(e) => setHealth(e.target.value)}
          sx={{ minWidth: 160 }}
        >
          <MenuItem value="">همه</MenuItem>
          {DEVICE_STATUS.map(([key, label]) => <MenuItem key={key} value={key}>{label}</MenuItem>)}
        </TextField>
        <FormControlLabel
          control={
            <Switch
              checked={includeRevoked}
              onChange={(e) => setIncludeRevoked(e.target.checked)}
            />
          }
          label="نمایش سوابق نصب"
        />
        <Button
          startIcon={<RefreshIcon />}
          onClick={load}
          sx={{ height: 40, whiteSpace: "nowrap" }}
        >
          به‌روزرسانی
        </Button>
      </Stack>
      {error && <Alert severity="error">{error}</Alert>}

      <Card variant="outlined" sx={{ borderRadius: 2 }}>
        {devices === null ? (
          <Box sx={{ p: 2 }}>
            <CircularProgress size={20} />
          </Box>
        ) : (
          <>
            <TableContainer>
              <Table size="small">
                <TableHead>
                  <TableRow>
                    <TableCell>پرسنل</TableCell>
                    <TableCell>سایت</TableCell>
                    <TableCell>گوشی</TableCell>
                    <TableCell>اتصال به حساب</TableCell>
                    <TableCell>دسترسی‌های گزارش‌شده</TableCell>
                    <TableCell>موتور</TableCell>
                    <TableCell>آخرین گزارش</TableCell>
                    <TableCell />
                  </TableRow>
                </TableHead>
                <TableBody>
                  {devices.length === 0 && (
                    <TableRow>
                      <TableCell colSpan={8}>
                        <Typography variant="body2" color="text.secondary">
                          موردی پیدا نشد.
                        </Typography>
                      </TableCell>
                    </TableRow>
                  )}
                  {devices
                    .slice(page * rowsPerPage, page * rowsPerPage + rowsPerPage)
                    .map((d) => (
                      <TableRow
                        key={d.id ?? `employee-${d.employee_id}`}
                        sx={d.revoked_at ? { opacity: 0.55 } : undefined}
                      >
                        <TableCell>
                          <Typography variant="body2">
                            {d.employee_name || "—"}
                          </Typography>
                          <Typography
                            variant="caption"
                            color="text.secondary"
                            sx={monoFontSx}
                          >
                            {d.personnel_code}
                          </Typography>
                        </TableCell>
                        <TableCell>{d.site_name || "—"}</TableCell>
                        <TableCell>
                          <Typography variant="body2">
                            {[d.manufacturer, d.model]
                              .filter(Boolean)
                              .join(" ") || (d.row_kind === "iphone" ? "آیفون" : d.row_kind === "no_install_record" ? "اندروید" : "—")}
                          </Typography>
                          <Typography variant="caption" color="text.secondary">
                            {d.id != null && `اندروید ${d.os_version || "؟"} · اپ ${d.app_version_name || "؟"}`}
                          </Typography>
                        </TableCell>
                        <TableCell sx={{ maxWidth: 320 }}>
                          {d.revoked_at ? (
                            <Chip size="small" label="باطل‌شده" />
                          ) : d.healthy ? (
                            <Chip size="small" color="success" label="متصل" />
                          ) : (
                            <Chip size="small" color="warning" label="بدون اتصال" />
                          )}
                          <Stack spacing={0.5} sx={{ mt: 0.5 }} alignItems="start">
                            {DEVICE_STATUS.filter(([key]) => !["healthy", "unhealthy"].includes(key) && d.flags?.includes(key))
                              .map(([key, label, tone]) => <Chip key={key} size="small" color={tone || "default"} variant="outlined" label={label} />)}
                          </Stack>
                          {includeRevoked && d.id && <details style={{ marginTop: 8 }}>
                            <summary style={{ cursor: "pointer" }}>سوابق نصب ({fa((d.history?.length || 0) + 1)})</summary>
                            <Typography variant="caption">آخرین ثبت · {faDateTime(d.created_at)}</Typography>
                            {d.history?.map((h, i) => <Box key={i} sx={{ borderTop: 1, borderColor: "divider", my: 1 }}>
                              {h.model || "—"} · {h.version || "—"}<br />
                              {faDateTime(h.registered)}
                              {h.revoked && <Typography variant="caption" display="block">ابطال · {faDateTime(h.revoked)} · {h.reason}</Typography>}
                            </Box>)}
                          </details>}
                        </TableCell>
                        <TableCell sx={{ minWidth: 180, maxWidth: 320 }}>
                          {d.id == null ? "—" : !d.status_reported_at ? "هنوز گزارشی نرسیده" : (
                            <Stack direction="row" spacing={0.5} flexWrap="wrap" useFlexGap>
                              {Object.entries({
                                perm_notifications: "اعلان",
                                perm_coarse_location: "موقعیت تقریبی",
                                perm_fine_location: "موقعیت دقیق",
                                perm_background_location: "موقعیت پس‌زمینه",
                                location_enabled: "مکان‌یابی گوشی",
                                battery_unrestricted: "باتری بدون محدودیت",
                                keep_permissions: "حفظ دسترسی‌ها",
                              }).map(([key, label]) => {
                                const required = summary?.permission_requirements?.[key.replace(/^perm_/, "")];
                                const grant = key === "perm_coarse_location" && d.perm_fine_location ? true : d[key];
                                return (
                                <Chip key={key} size="small" variant="outlined"
                                  color={grant === true ? "success" : required && grant === false ? "warning" : "default"}
                                  label={`${label} · ${grant == null ? "نامشخص" : grant ? "فعال" : "غیرفعال"}`} />
                                );
                              })}
                            </Stack>
                          )}
                        </TableCell>
                        <TableCell>
                          <Tooltip
                            title={
                              d.id == null ? "" : d.has_gms === false
                                ? "بدون سرویس‌های گوگل (موتور داخلی اندروید)"
                                : "سرویس‌های گوگل"
                            }
                          >
                            <span>
                              {d.geofence_engine === "platform"
                                ? "داخلی"
                                : d.geofence_engine === "gms"
                                  ? "گوگل"
                                  : "—"}
                            </span>
                          </Tooltip>
                        </TableCell>
                        <TableCell sx={{ whiteSpace: "nowrap" }}>
                          {faDateTime(d.status_reported_at)}
                        </TableCell>
                        <TableCell>
                          {d.id != null && !d.revoked_at && (
                            <Button
                              size="small"
                              color="error"
                              onClick={() => handleRevoke(d)}
                            >
                              ابطال
                            </Button>
                          )}
                        </TableCell>
                      </TableRow>
                    ))}
                </TableBody>
              </Table>
            </TableContainer>
            <TablePagination
              component="div"
              count={devices.length}
              page={page}
              onPageChange={(_, p) => setPage(p)}
              rowsPerPage={rowsPerPage}
              rowsPerPageOptions={[rowsPerPage]}
              labelDisplayedRows={({ from, to, count }) =>
                `${from}–${to} از ${count}`
              }
            />
          </>
        )}
      </Card>
    </Stack>
  );
}

// ---------------------------------------------------------------- رویدادها

const TRANSITION_LABELS = { enter: "ورود", dwell: "ورود", exit: "خروج" };

function EventsTab(props) {
  return <SiteFilterScope permission="mobile.devices"><EventsTabContent {...props} /></SiteFilterScope>;
}

function EventsTabContent({ labels }) {
  const [siteId, setSiteId] = useReportSite();
  const [status, setStatus] = useState("");
  const [searchInput, setSearchInput] = useState("");
  const search = useDebounced(searchInput.trim());
  const [page, setPage] = useState(0);
  const [data, setData] = useState(null);
  const [error, setError] = useState("");
  const rowsPerPage = 50;

  const load = useCallback(async () => {
    setError("");
    try {
      setData(
        await fetchGeofenceEvents({
          siteId,
          status,
          search,
          limit: rowsPerPage,
          offset: page * rowsPerPage,
        }),
      );
    } catch (err) {
      setError(errorText(err, "دریافت رویدادها ناموفق بود."));
    }
  }, [siteId, status, search, page]);

  useEffect(() => {
    load();
  }, [load]);

  return (
    <Stack spacing={2}>
      <Stack
        direction={{ xs: "column", sm: "row" }}
        spacing={1.5}
        alignItems={{ xs: "stretch", sm: "flex-end" }}
        flexWrap="wrap"
        useFlexGap
      >
        <SiteFilterSelect
          value={siteId}
          onChange={(v) => (setSiteId(v), setPage(0))}
          permission="mobile.devices"
          size="small"
        />
        <TextField
          select
          size="small"
          label="نتیجه"
          value={status}
          onChange={(e) => (setStatus(e.target.value), setPage(0))}
          sx={{ minWidth: 180 }}
        >
          <MenuItem value="">همه</MenuItem>
          {Object.entries(labels.event_status || {}).map(([k, v]) => (
            <MenuItem key={k} value={k}>
              {v}
            </MenuItem>
          ))}
        </TextField>
        <SearchField
          value={searchInput}
          onChange={(text) => (setSearchInput(text), setPage(0))}
          size="small"
          fullWidth={false}
          sx={{ minWidth: 260, flexGrow: 1 }}
        />
        <Button
          startIcon={<RefreshIcon />}
          onClick={load}
          sx={{ height: 40, whiteSpace: "nowrap" }}
        >
          به‌روزرسانی
        </Button>
      </Stack>
      <Typography variant="caption" color="text.secondary">
        هفت روز اخیر. رکوردهای «ثبت شد» در گزارش ورود و خروج با برچسب «خودکار»
        دیده می‌شوند و به کاراوب نوشته نمی‌شوند.
      </Typography>
      {error && <Alert severity="error">{error}</Alert>}
      <Card variant="outlined" sx={{ borderRadius: 2 }}>
        {data === null ? (
          <Box sx={{ p: 2 }}>
            <CircularProgress size={20} />
          </Box>
        ) : (
          <>
            <TableContainer>
              <Table size="small">
                <TableHead>
                  <TableRow>
                    <TableCell>زمان</TableCell>
                    <TableCell>پرسنل</TableCell>
                    <TableCell>سایت</TableCell>
                    <TableCell>نوع</TableCell>
                    <TableCell>نتیجه</TableCell>
                    <TableCell>دقت / فاصله</TableCell>
                  </TableRow>
                </TableHead>
                <TableBody>
                  {data.items.length === 0 && (
                    <TableRow>
                      <TableCell colSpan={6}>
                        <Typography variant="body2" color="text.secondary">
                          رویدادی ثبت نشده است.
                        </Typography>
                      </TableCell>
                    </TableRow>
                  )}
                  {data.items.map((e) => (
                    <TableRow key={e.id}>
                      <TableCell sx={{ whiteSpace: "nowrap" }}>
                        {faDateTime(e.occurred_at)}
                      </TableCell>
                      <TableCell>
                        {e.employee_name || "—"}{" "}
                        <Typography
                          component="span"
                          variant="caption"
                          color="text.secondary"
                          sx={monoFontSx}
                        >
                          {e.personnel_code}
                        </Typography>
                      </TableCell>
                      <TableCell>{e.site_name || "—"}</TableCell>
                      <TableCell>
                        {TRANSITION_LABELS[e.transition] || e.transition}
                      </TableCell>
                      <TableCell>
                        <Chip
                          size="small"
                          variant="outlined"
                          color={
                            e.status === "logged"
                              ? "success"
                              : e.status === "mock"
                                ? "error"
                                : "default"
                          }
                          label={labels.event_status?.[e.status] || e.status}
                        />
                      </TableCell>
                      <TableCell>
                        {e.accuracy_meters != null
                          ? `${fa(Math.round(e.accuracy_meters))} م`
                          : "—"}
                        {e.distance_meters != null
                          ? ` / ${fa(Math.round(e.distance_meters))} م`
                          : ""}
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </TableContainer>
            <TablePagination
              component="div"
              count={data.total}
              page={page}
              onPageChange={(_, p) => setPage(p)}
              rowsPerPage={rowsPerPage}
              rowsPerPageOptions={[rowsPerPage]}
              labelDisplayedRows={({ from, to, count }) =>
                `${from}–${to} از ${count}`
              }
            />
          </>
        )}
      </Card>
    </Stack>
  );
}

// ---------------------------------------------------------------- معافیت‌ها

function ExemptionsTab() {
  const [items, setItems] = useState(null);
  const [reason, setReason] = useState("");
  const [error, setError] = useState("");

  const load = useCallback(() => {
    fetchExemptions()
      .then(setItems)
      .catch((err) => setError(errorText(err, "دریافت معافیت‌ها ناموفق بود.")));
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  async function handleAdd(emp) {
    setError("");
    try {
      await addExemption(emp.id, reason.trim());
      setReason("");
      load();
    } catch (err) {
      setError(errorText(err, "افزودن معافیت ناموفق بود."));
    }
  }

  async function handleDelete(id) {
    try {
      await deleteExemption(id);
      load();
    } catch (err) {
      setError(errorText(err, "حذف معافیت ناموفق بود."));
    }
  }

  return (
    <Stack spacing={2} sx={{ maxWidth: 820 }}>
      <Alert severity="info">
        آیفون و کامپیوتر خودکار معاف‌اند. اینجا فقط پرسنلی را اضافه کنید که با
        گوشی اندروید کار می‌کنند ولی به دلیل خاص نباید ملزم به نصب اپ باشند.
      </Alert>
      <Card variant="outlined" sx={{ p: 2, borderRadius: 2 }}>
        <Stack direction={{ xs: "column", sm: "row" }} spacing={1.5}>
          <TextField
            size="small"
            label="دلیل (اختیاری)"
            value={reason}
            onChange={(e) => setReason(e.target.value)}
            sx={{ flex: 1 }}
          />
          <Box sx={{ flex: 1 }}>
            <EmployeePicker
              label="افزودن پرسنل معاف"
              onSelect={handleAdd}
              excludeIds={(items || []).map((x) => x.employee_id)}
            />
          </Box>
        </Stack>
      </Card>
      {error && <Alert severity="error">{error}</Alert>}
      <Card variant="outlined" sx={{ borderRadius: 2 }}>
        {items === null ? (
          <Box sx={{ p: 2 }}>
            <CircularProgress size={20} />
          </Box>
        ) : items.length === 0 ? (
          <Typography variant="body2" color="text.secondary" sx={{ p: 2 }}>
            کسی معاف نشده است.
          </Typography>
        ) : (
          <Table size="small">
            <TableHead>
              <TableRow>
                <TableCell>پرسنل</TableCell>
                <TableCell>سایت</TableCell>
                <TableCell>دلیل</TableCell>
                <TableCell>تاریخ</TableCell>
                <TableCell />
              </TableRow>
            </TableHead>
            <TableBody>
              {items.map((x) => (
                <TableRow key={x.id}>
                  <TableCell>
                    {x.employee_name}{" "}
                    <Typography
                      component="span"
                      variant="caption"
                      color="text.secondary"
                      sx={monoFontSx}
                    >
                      {x.personnel_code}
                    </Typography>
                  </TableCell>
                  <TableCell>{x.site_name || "—"}</TableCell>
                  <TableCell>{x.reason || "—"}</TableCell>
                  <TableCell>{faDateTime(x.created_at)}</TableCell>
                  <TableCell>
                    <Button
                      size="small"
                      color="error"
                      startIcon={<DeleteOutlineIcon />}
                      onClick={() => handleDelete(x.id)}
                    >
                      حذف
                    </Button>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
      </Card>
    </Stack>
  );
}

// ---------------------------------------------------------------- تنظیمات و نسخه‌ها

const NUM_FIELDS = [
  [
    "loitering_seconds",
    "مکث داخل محدوده پیش از ثبت ورود (ثانیه)",
    "فقط گوشی‌های دارای سرویس گوگل؛ جلوی ثبت هنگام عبور از کنار کارخانه را می‌گیرد.",
  ],
  [
    "responsiveness_seconds",
    "تأخیر مجاز اعلان رویداد (ثانیه)",
    "عدد بیشتر = مصرف باتری کمتر و ثبت دیرتر.",
  ],
  [
    "repeat_guard_hours",
    "نادیده گرفتن ورود پشت ورود (ساعت)",
    "ورودِ دوباره بدون خروج در این بازه ثبت نمی‌شود (همین‌طور خروج پشت خروج).",
  ],
  [
    "status_stale_days",
    "بی‌خبری مجاز گوشی (روز)",
    "پس از این مدت، گزارش دسترسی‌های گوشی قدیمی محسوب می‌شود.",
  ],
  [
    "min_version_code",
    "حداقل نسخه‌ی مجاز اپ (versionCode)",
    "۰ = بدون محدودیت. نسخه‌های قدیمی‌تر «نیازمند به‌روزرسانی» می‌شوند.",
  ],
];

function SettingsTab() {
  const [form, setForm] = useState(null);
  const [result, setResult] = useState(null);
  const [saving, setSaving] = useState(false);
  const [releases, setReleases] = useState(null);
  const [upload, setUpload] = useState({
    file: null,
    versionCode: "",
    versionName: "",
    notes: "",
  });
  const [progress, setProgress] = useState(null);
  const [uploadResult, setUploadResult] = useState(null);

  const loadReleases = () =>
    fetchReleases()
      .then(setReleases)
      .catch(() => setReleases([]));

  useEffect(() => {
    fetchMobileSettings()
      .then((s) =>
        setForm(
          Object.fromEntries(
            Object.entries(s).map(([k, v]) => [
              k,
              typeof v === "number" ? String(v) : v,
            ]),
          ),
        ),
      )
      .catch((err) =>
        setResult({
          success: false,
          message: errorText(err, "دریافت تنظیمات ناموفق بود."),
        }),
      );
    loadReleases();
  }, []);

  async function handleSave() {
    setSaving(true);
    setResult(null);
    try {
      const payload = { ...form };
      NUM_FIELDS.forEach(([k]) => (payload[k] = Number(form[k] || 0)));
      const saved = await saveMobileSettings(payload);
      setForm(
        Object.fromEntries(
          Object.entries(saved).map(([k, v]) => [
            k,
            typeof v === "number" ? String(v) : v,
          ]),
        ),
      );
      setResult({
        success: true,
        message:
          "ذخیره شد. گوشی‌ها تغییر را در باز شدن بعدی اپ یا گزارش روزانه می‌گیرند.",
      });
    } catch (err) {
      setResult({
        success: false,
        message: errorText(err, "ذخیره ناموفق بود."),
      });
    } finally {
      setSaving(false);
    }
  }

  async function handleUpload() {
    setUploadResult(null);
    setProgress(0);
    try {
      await uploadRelease(
        {
          file: upload.file,
          versionCode: Number(normalizeSearchText(upload.versionCode)),
          versionName: normalizeSearchText(upload.versionName).trim(),
          notes: upload.notes,
        },
        setProgress,
      );
      setUpload({ file: null, versionCode: "", versionName: "", notes: "" });
      setUploadResult({
        success: true,
        message: "نسخه منتشر شد؛ لینک دانلود پرتال همین نسخه را می‌دهد.",
      });
      loadReleases();
    } catch (err) {
      setUploadResult({
        success: false,
        message: errorText(err, "بارگذاری ناموفق بود."),
      });
    } finally {
      setProgress(null);
    }
  }

  async function handleDeleteRelease(id) {
    if (!window.confirm("این نسخه حذف شود؟")) return;
    await deleteRelease(id).catch(() => {});
    loadReleases();
  }

  return (
    <Stack spacing={2} sx={{ maxWidth: 820 }}>
      <Card variant="outlined" sx={{ p: 2.5, borderRadius: 2 }}>
        <Typography variant="subtitle2" fontWeight={700}>
          ورود و خروج خودکار
        </Typography>
        <Divider sx={{ my: 1.5 }} />
        {!form ? (
          result ? (
            <Alert severity="error">{result.message}</Alert>
          ) : (
            <CircularProgress size={20} />
          )
        ) : (
          <>
            <FormControlLabel
              control={
                <Switch
                  checked={Boolean(form.auto_clock_enabled)}
                  onChange={(e) =>
                    setForm((f) => ({
                      ...f,
                      auto_clock_enabled: e.target.checked,
                    }))
                  }
                />
              }
              label="ثبت خودکار ورود و خروج با Geofencing"
            />
            <FormControlLabel
              control={
                <Switch
                  checked={form.online_tracking_enabled !== false}
                  onChange={(e) =>
                    setForm((f) => ({
                      ...f,
                      online_tracking_enabled: e.target.checked,
                    }))
                  }
                />
              }
              label="آنلاین در محیط کار: مدت اتصال اینترنت اندروید در بازهٔ تردد شیفت (بدون موقعیت مکانی)"
            />
            <Grid container spacing={1.5} sx={{ mt: 0.5 }}>
              {NUM_FIELDS.map(([key, label, help]) => (
                <Grid item xs={12} sm={6} key={key}>
                  <TextField
                    size="small"
                    fullWidth
                    label={label}
                    value={form[key]}
                    helperText={help}
                    onChange={(e) =>
                      setForm((f) => ({
                        ...f,
                        [key]: normalizeSearchText(e.target.value).replace(
                          /[^0-9]/g,
                          "",
                        ),
                      }))
                    }
                    inputProps={{ inputMode: "numeric", dir: "ltr" }}
                  />
                </Grid>
              ))}
            </Grid>
            <TextField
              size="small"
              fullWidth
              sx={{ mt: 2 }}
              label="اثر انگشت SHA-256 کلید امضای اپ"
              value={form.signing_sha256 || ""}
              onChange={(e) =>
                setForm((f) => ({ ...f, signing_sha256: e.target.value }))
              }
              helperText="از خروجی «ساخت کلید امضا» در GitHub کپی کنید. در assetlinks.json سایت نوشته می‌شود تا اپ بدون نوار آدرس باز شود."
              inputProps={{
                dir: "ltr",
                style: { fontFamily: "monospace", fontSize: 12 },
              }}
            />
            {result && (
              <Alert
                severity={result.success ? "success" : "error"}
                sx={{ mt: 2 }}
              >
                {result.message}
              </Alert>
            )}
            <Button
              variant="contained"
              sx={{ mt: 2 }}
              startIcon={
                saving ? (
                  <CircularProgress size={16} color="inherit" />
                ) : (
                  <SaveOutlinedIcon />
                )
              }
              onClick={handleSave}
              disabled={saving}
            >
              ذخیره
            </Button>
          </>
        )}
      </Card>

      <Card variant="outlined" sx={{ p: 2.5, borderRadius: 2 }}>
        <Typography variant="subtitle2" fontWeight={700}>
          انتشار نسخه‌ی جدید اپ
        </Typography>
        <Typography
          variant="caption"
          color="text.secondary"
          sx={{ display: "block", mt: 0.5 }}
        >
          فایل APK ساخته‌شده در GitHub (بخش Actions ← آخرین اجرا ← Artifacts) را
          اینجا بارگذاری کنید. versionCode و versionName در همان صفحه‌ی ساخت
          نوشته شده‌اند.
        </Typography>
        <Divider sx={{ my: 1.5 }} />
        <Stack spacing={1.5}>
          <Button
            variant="outlined"
            component="label"
            startIcon={<UploadFileOutlinedIcon />}
            sx={{ alignSelf: "flex-start" }}
          >
            {upload.file ? upload.file.name : "انتخاب فایل APK"}
            <input
              hidden
              type="file"
              accept=".apk,application/vnd.android.package-archive"
              onChange={(e) =>
                setUpload((u) => ({ ...u, file: e.target.files?.[0] || null }))
              }
            />
          </Button>
          <Stack direction={{ xs: "column", sm: "row" }} spacing={1.5}>
            <TextField
              size="small"
              label="versionCode (عدد)"
              value={upload.versionCode}
              onChange={(e) =>
                setUpload((u) => ({ ...u, versionCode: e.target.value }))
              }
              inputProps={{ inputMode: "numeric", dir: "ltr" }}
            />
            <TextField
              size="small"
              label="versionName (مثلاً 1.0.3)"
              value={upload.versionName}
              onChange={(e) =>
                setUpload((u) => ({ ...u, versionName: e.target.value }))
              }
              inputProps={{ dir: "ltr" }}
            />
          </Stack>
          <ReleaseNotesField
            value={upload.notes}
            onChange={notes => setUpload(u => ({ ...u, notes }))}
          />
          {progress !== null && (
            <LinearProgress variant="determinate" value={progress} />
          )}
          {uploadResult && (
            <Alert severity={uploadResult.success ? "success" : "error"}>
              {uploadResult.message}
            </Alert>
          )}
          <Button
            variant="contained"
            sx={{ alignSelf: "flex-start" }}
            disabled={
              !upload.file ||
              !upload.versionCode ||
              !upload.versionName ||
              progress !== null
            }
            onClick={handleUpload}
          >
            انتشار
          </Button>
        </Stack>
        <Divider sx={{ my: 2 }} />
        {releases === null ? (
          <CircularProgress size={20} />
        ) : releases.length === 0 ? (
          <Typography variant="body2" color="text.secondary">
            هنوز نسخه‌ای منتشر نشده است.
          </Typography>
        ) : (
          <Table size="small">
            <TableHead>
              <TableRow>
                <TableCell>نسخه</TableCell>
                <TableCell>versionCode</TableCell>
                <TableCell>حجم</TableCell>
                <TableCell>تاریخ</TableCell>
                <TableCell>تغییرات</TableCell>
                <TableCell />
              </TableRow>
            </TableHead>
            <TableBody>
              {releases.map((r, i) => (
                <TableRow key={r.id}>
                  <TableCell>
                    {r.version_name}{" "}
                    {i === 0 && (
                      <Chip
                        size="small"
                        color="primary"
                        label="فعلی"
                        sx={{ ms: 0.5 }}
                      />
                    )}
                  </TableCell>
                  <TableCell sx={monoFontSx}>{r.version_code}</TableCell>
                  <TableCell>
                    {fa(Math.round((r.file_size / 1048576) * 10) / 10)} MB
                  </TableCell>
                  <TableCell>{faDateTime(r.uploaded_at)}</TableCell>
                  <TableCell sx={{ maxWidth: 240, whiteSpace: "pre-line", overflowWrap: "anywhere" }}>{r.notes || "—"}</TableCell>
                  <TableCell>
                    <Button
                      size="small"
                      color="error"
                      onClick={() => handleDeleteRelease(r.id)}
                    >
                      حذف
                    </Button>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
      </Card>
    </Stack>
  );
}
