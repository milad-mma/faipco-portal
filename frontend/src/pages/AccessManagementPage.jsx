/**
 * صفحه مدیریت دسترسی: جست‌وجوی پرسنل (محدود به سایت‌هایی که کاربر روی آن‌ها
 * مجوز users.manage دارد) و باز کردن دیالوگ اختصاص نقش/سرپرستی واحد، به‌همراه
 * جدول نمای کلی همه پرسنلی که نقش سازمانی یا سرپرستی واحد دارند.
 */
import { useEffect, useState } from "react";
import {
  Alert,
  Box,
  Button,
  Card,
  Chip,
  CircularProgress,
  Stack,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
  Tooltip,
  Typography,
} from "@mui/material";
import AdminPanelSettingsOutlinedIcon from "@mui/icons-material/AdminPanelSettingsOutlined";
import { fetchEmployees } from "../api/employees";
import { fetchMyAccessibleSites, fetchSites } from "../api/sites";
import { fetchAccessOverview } from "../api/users";
import { monoFontSx } from "../theme";
import { roleDisplayName } from "../utils/roleLabels";
import AssignAccessDialog from "../components/AssignAccessDialog";
import SiteTransferReviewCard from "../components/SiteTransferReviewCard";
import SearchField from "../components/SearchField";
import useDebounced from "../hooks/useDebounced";

// کامپوننت صفحه؛ ورودی ندارد. داده سایت‌ها، نمای کلی دسترسی و نتایج جست‌وجو را مدیریت می‌کند
export default function AccessManagementPage() {
  const [sites, setSites] = useState([]);
  const [overview, setOverview] = useState(null); // فهرست دارندگان نقش/سرپرستی؛ null = در حال بارگذاری
  const [mySiteIds, setMySiteIds] = useState(undefined); // undefined = هنوز لود نشده، null = نامحدود

  const [search, setSearch] = useState("");
  // متن جست‌وجو با تأخیر ۳۰۰ میلی‌ثانیه به سرور می‌رود تا با هر حرف یک درخواست نرود
  const debouncedSearch = useDebounced(search, 300);
  const [results, setResults] = useState([]); // نتایج جست‌وجوی پرسنل
  const [accessEmployee, setAccessEmployee] = useState(null); // پرسنلی که دیالوگ دسترسی برایش باز است؛ null = دیالوگ بسته
  const [transfersRefreshKey, setTransfersRefreshKey] = useState(0); // افزایش آن فهرست جابه‌جایی‌ها را تازه می‌کند

  const [scopeError, setScopeError] = useState(false);
  const [scopeRetry, setScopeRetry] = useState(0);
  useEffect(() => {
    let active = true;
    setScopeError(false);
    Promise.all([fetchSites(), fetchMyAccessibleSites("users.manage")])
      .then(([locations, scope]) => {
        if (!active) return;
        const ids = scope.unrestricted ? null : scope.sites.map(s => s.id);
        setSites(locations);
        setMySiteIds(ids);
      }).catch(() => { if (active) setScopeError(true); });
    return () => { active = false; };
  }, [scopeRetry]);
  useEffect(() => { loadOverview(); }, []);

  // نمای کلی دسترسی‌ها را از سرور می‌گیرد و در overview می‌گذارد
  function loadOverview() {
    fetchAccessOverview().then(setOverview);
  }

  // جست‌وجوی پرسنل بعد از تغییر عبارت تأخیردار؛ متن خالی درخواستی نمی‌فرستد و
  // تا وقتی سایت‌های مجاز لود نشده‌اند جست‌وجو انجام نمی‌شود
  useEffect(() => {
    if (!debouncedSearch || mySiteIds === undefined) {
      setResults([]);
      return;
    }
    let cancelled = false; // جلوگیری از نشستن پاسخ درخواست قدیمی روی نتایج جدید
    (async () => {
      let items;
      if (mySiteIds === null) {
        // نامحدود — یک جست‌وجوی ساده کافی است
        const data = await fetchEmployees({ search: debouncedSearch });
        items = data.items;
      } else {
        // محدود به چند سایت خاص — چون fetchEmployees فقط یک siteId
        // می‌گیرد، برای هر سایت مجاز جدا جست‌وجو و نتایج را با هم ادغام می‌کنیم
        const pages = await Promise.all(
          mySiteIds.map((siteId) =>
            fetchEmployees({ search: debouncedSearch, siteId }),
          ),
        );
        items = pages.flatMap((p) => p.items);
      }
      if (!cancelled) setResults(items);
    })();
    return () => {
      cancelled = true;
    };
  }, [debouncedSearch, mySiteIds]);

  // نام سایت را از روی id برمی‌گرداند؛ در صورت نبودن «—»
  const siteLabel = (id) => sites.find((s) => s.id === id)?.name || "—";

  // دیالوگ دسترسی را می‌بندد و جدول نمای کلی را دوباره بارگذاری می‌کند
  function closeAccessDialog() {
    setAccessEmployee(null);
    loadOverview(); // بعد از تغییر احتمالی، جدول نمای کلی را تازه کن
    setTransfersRefreshKey((k) => k + 1); // نقش‌های نمایش‌داده‌شده در کارت جابه‌جایی‌ها هم تازه شوند
  }

  if (scopeError) return <Alert severity="error"
    action={<Button onClick={() => setScopeRetry(n => n + 1)}>تلاش دوباره</Button>}>
    دریافت سایت‌ها و محدودهٔ دسترسی ناموفق بود.
  </Alert>;
  if (mySiteIds === undefined) return <CircularProgress size={24} />;

  return (
    <Box>
      <Typography variant="h5" fontWeight={700} sx={{ mb: 0.5 }}>
        مدیریت دسترسی
      </Typography>
      <Typography variant="body2" color="text.secondary" sx={{ mb: 3 }}>
        شخص مورد نظر را از بین پرسنل جستجو کنید و مستقیماً نقش سازمانی (مدیر
        سایت / مدیر میانی) یا سرپرستی یک یا چند واحد را به او اختصاص دهید.
      </Typography>

      {/* جابه‌جایی‌های بین سایت‌ها که نقش‌هایشان هنوز بازبینی نشده (فقط اگر موردی باشد) */}
      <SiteTransferReviewCard
        onOpenAccess={setAccessEmployee}
        refreshKey={transfersRefreshKey}
      />

      {/* کارت جست‌وجوی پرسنل و جدول نتایج */}
      <Card variant="outlined" sx={{ p: 3, borderRadius: 3, mb: 3 }}>
        <SearchField
          placeholder="جست‌وجوی نام، کد پرسنلی یا کد ملی برای دادن دسترسی…"
          value={search}
          onChange={setSearch}
        />

        {/* جدول نتایج جست‌وجو با دکمه «دسترسی» برای هر پرسنل */}
        {results.length > 0 && (
          <TableContainer sx={{ mt: 2 }}>
            <Table size="small">
              <TableHead>
                <TableRow>
                  <TableCell>کد پرسنلی</TableCell>
                  <TableCell>نام و نام خانوادگی</TableCell>
                  <TableCell>سایت</TableCell>
                  <TableCell align="center">اقدام</TableCell>
                </TableRow>
              </TableHead>
              <TableBody>
                {results.map((emp) => (
                  <TableRow key={emp.id} hover>
                    <TableCell sx={monoFontSx}>{emp.personnel_code}</TableCell>
                    <TableCell>
                      {emp.first_name} {emp.last_name}
                    </TableCell>
                    <TableCell>{siteLabel(emp.site_id)}</TableCell>
                    <TableCell align="center">
                      <Button
                        size="small"
                        startIcon={<AdminPanelSettingsOutlinedIcon />}
                        onClick={() => setAccessEmployee(emp)}
                      >
                        دسترسی
                      </Button>
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </TableContainer>
        )}
        {search && results.length === 0 && (
          <Typography variant="body2" color="text.secondary" sx={{ mt: 2 }}>
            پرسنلی با این عبارت پیدا نشد.
          </Typography>
        )}
      </Card>

      {/* جدول جداگانه: همه کسانی که هر نوع دسترسی/نقشی دارند */}
      <Card variant="outlined" sx={{ borderRadius: 3, overflow: "hidden" }}>
        <Box sx={{ p: 3, pb: 0 }}>
          <Typography variant="subtitle1" fontWeight={700}>
            نمای کلی دسترسی‌ها
          </Typography>
          <Typography variant="body2" color="text.secondary">
            همه پرسنلی که هر نوع نقش سازمانی یا سرپرستی واحد دارند
          </Typography>
        </Box>
        <TableContainer sx={{ mt: 2 }}>
          <Table>
            <TableHead>
              <TableRow>
                <TableCell>کد پرسنلی</TableCell>
                <TableCell>نام و نام خانوادگی</TableCell>
                <TableCell>سایت</TableCell>
                <TableCell>نقش‌ها</TableCell>
                <TableCell>مجوزهای مستقیم</TableCell>
                <TableCell>سرپرست کدام واحدها</TableCell>
              </TableRow>
            </TableHead>
            <TableBody>
              {overview === null ? (
                <TableRow>
                  <TableCell colSpan={6}>
                    <Box
                      sx={{ display: "flex", justifyContent: "center", py: 3 }}
                    >
                      <CircularProgress size={24} />
                    </Box>
                  </TableCell>
                </TableRow>
              ) : (
                <>
                  {overview.length === 0 && (
                    <TableRow>
                      <TableCell colSpan={6}>
                        <Typography
                          variant="body2"
                          color="text.secondary"
                          sx={{ py: 3, textAlign: "center" }}
                        >
                          هنوز هیچ‌کس نقش سازمانی، مجوز مستقیم یا سرپرستی واحدی
                          ندارد.
                        </Typography>
                      </TableCell>
                    </TableRow>
                  )}
                  {/* یک ردیف برای هر پرسنل: نقش‌ها (با سایت یا «سراسری») و واحدهای تحت سرپرستی */}
                  {overview.map((entry) => (
                    <TableRow key={entry.employee_id} hover>
                      <TableCell sx={monoFontSx}>
                        {entry.personnel_code}
                      </TableCell>
                      <TableCell>
                        {entry.first_name} {entry.last_name}
                      </TableCell>
                      <TableCell>{entry.site_name}</TableCell>
                      <TableCell>
                        <Stack
                          direction="row"
                          spacing={0.5}
                          flexWrap="wrap"
                          useFlexGap
                        >
                          {entry.roles.length === 0 && (
                            <Typography
                              variant="caption"
                              color="text.secondary"
                            >
                              —
                            </Typography>
                          )}
                          {entry.roles.map((r, i) => (
                            <Chip
                              key={i}
                              size="small"
                              color="primary"
                              variant="outlined"
                              label={
                                roleDisplayName(r.role_name) +
                                (r.site_name
                                  ? ` — ${r.site_name}`
                                  : " (همهٔ سایت‌های فعلی و آینده)")
                              }
                            />
                          ))}
                        </Stack>
                      </TableCell>
                      <TableCell>
                        {/* مجوزهای خارج از نقش (استثناها) — چیپ متمایز تا گم نشوند */}
                        <Stack
                          direction="row"
                          spacing={0.5}
                          flexWrap="wrap"
                          useFlexGap
                        >
                          {(entry.direct_permissions || []).length === 0 && (
                            <Typography
                              variant="caption"
                              color="text.secondary"
                            >
                              —
                            </Typography>
                          )}
                          {(entry.direct_permissions || []).map((p, i) => (
                            <Tooltip key={i} title={p.description || ""} arrow>
                              <Chip
                                size="small"
                                color="secondary"
                                variant="outlined"
                                label={
                                  p.code +
                                  (p.site_name
                                    ? ` — ${p.site_name}`
                                    : " (همهٔ سایت‌های فعلی و آینده)")
                                }
                              />
                            </Tooltip>
                          ))}
                        </Stack>
                      </TableCell>
                      <TableCell>
                        <Stack
                          direction="row"
                          spacing={0.5}
                          flexWrap="wrap"
                          useFlexGap
                        >
                          {entry.supervised_departments.length === 0 && (
                            <Typography
                              variant="caption"
                              color="text.secondary"
                            >
                              —
                            </Typography>
                          )}
                          {entry.supervised_departments.map((d) => (
                            <Chip
                              key={d.id}
                              size="small"
                              label={`${d.name} (${d.site_name})`}
                            />
                          ))}
                        </Stack>
                      </TableCell>
                    </TableRow>
                  ))}
                </>
              )}
            </TableBody>
          </Table>
        </TableContainer>
      </Card>

      {/* دیالوگ اختصاص دسترسی؛ فقط سایت‌های مجاز کاربر به آن داده می‌شود */}
      <AssignAccessDialog
        employee={accessEmployee}
        sites={
          mySiteIds === null
            ? sites
            : sites.filter((s) => mySiteIds.includes(s.id))
        }
        allSites={sites}
        onClose={closeAccessDialog}
      />
    </Box>
  );
}
