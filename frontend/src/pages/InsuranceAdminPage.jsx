import { apiClient } from "../api/client";
import {
  PolicyEditor,
  PeriodSelect,
  Changes,
  Coverage,
} from "../components/InsurancePeriods";
import { useEffect, useState } from "react";
import {
  Alert,
  Box,
  Button,
  Card,
  Chip,
  CircularProgress,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  FormControlLabel,
  Grid,
  IconButton,
  MenuItem,
  Stack,
  Switch,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TablePagination,
  TableRow,
  TextField,
  Typography,
} from "@mui/material";
import DownloadOutlinedIcon from "@mui/icons-material/DownloadOutlined";
import DeleteOutlineOutlinedIcon from "@mui/icons-material/DeleteOutlineOutlined";
import VisibilityOutlinedIcon from "@mui/icons-material/VisibilityOutlined";
import AddOutlinedIcon from "@mui/icons-material/AddOutlined";
import SaveOutlinedIcon from "@mui/icons-material/SaveOutlined";
import { useSearchParams } from "react-router-dom";
import BackLink from "../components/BackLink";
import EmployeeSearchField from "../components/EmployeeSearchField";
import JalaliDateTimePicker from "../components/JalaliDateTimePicker";
import PillTabs from "../components/PillTabs";
import SiteFilterSelect from "../components/SiteFilterSelect";
import InsuranceRateInfo from "../components/InsuranceRateInfo";
import LinkifiedText from "../components/LinkifiedText";
import { useAuth } from "../context/AuthContext";
import SearchField from "../components/SearchField";
import useDebounced from "../hooks/useDebounced";
import {
  deleteInsuranceRegistration,
  downloadInsuranceDocument,
  downloadInsuranceExport,
  fetchInsuranceRegistration,
  fetchInsuranceRegistrations,
  fetchInsuranceSettings,
  fetchInsuranceSiteStatuses,
  rejectInsuranceDocument,
  reviewInsuranceLeft,
  fetchInsuranceGrants,
  addInsuranceGrant,
  deleteInsuranceGrant,
  setInsuranceSiteEnabled,
  updateInsuranceSettings,
} from "../api/insurance";

/**
 * صفحه‌ی مدیریت بیمه تکمیلی (مسیر /insurance/admin).
 * دو تب دارد: «ثبت‌نام‌ها» (فهرست، جستجو، جزئیات، حذف، خروجی Excel) برای
 * دارندگان insurance.view و «تنظیمات» (فعال/غیرفعال، جدول نرخ، نکات) برای
 * دارندگان insurance.manage.
 */

// برچسب کدهای عددی جنسیت/تأهل و عنوان فارسی انواع عضو
const GENDER_LABEL = { 1: "مرد", 2: "زن" };
const MARITAL_LABEL = { 2: "مجرد", 3: "متاهل" };
// عبارتی که در عنوان/متن اطلاعیه‌ی رد مدرک با نام و نام خانوادگی عضو جایگزین می‌شود (هم‌نام با بک‌اند)
const MEMBER_PLACEHOLDER = "{نام عضو}";
const RELATION_LABEL = {
  spouse: "همسر",
  son: "فرزند پسر",
  daughter: "فرزند دختر",
  father: "پدر",
  mother: "مادر",
};
// تاریخ ISO را به تاریخ شمسی کوتاه تبدیل می‌کند؛ خالی → «—»
const faDate = (iso) => (iso ? new Date(iso).toLocaleDateString("fa-IR") : "—");

// یک Blob را با نام داده‌شده در مرورگر دانلود می‌کند (لینک موقت ساخته و کلیک می‌شود)
function saveBlob(blob, name) {
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 2000);
}

/**
 * پنجره‌ی جزئیات یک ثبت‌نام: مشخصات شخص اصلی، جدول اعضا با دکمه‌ی دانلود مدرک
 * و (برای دارنده‌ی insurance.manage) دکمه‌ی حذف کل ثبت‌نام.
 * ورودی: شناسه‌ی ثبت‌نام، تابع بستن، مجوز مدیریت و تابع اطلاع از حذف.
 */
function RegistrationDialog({ id, onClose, canManage, onDeleted, onChanged }) {
  const [reg, setReg] = useState(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [rejectTarget, setRejectTarget] = useState(null); // عضوی که پنجره‌ی تأیید رد مدرکش باز است
  const [notice, setNotice] = useState(""); // پیام موفقیت رد مدرک
  const [rejectText, setRejectText] = useState({ title: "", body: "" }); // متن قابل ویرایش اطلاعیه‌ی رد

  // باز کردن پنجره‌ی رد: متن پیش‌فرض از تنظیمات خوانده و «{نام عضو}» با نام عضو جایگزین می‌شود
  async function openReject(member) {
    const name = `${member.first_name} ${member.last_name}`.trim();
    let title = "مدرک بیمه تکمیلی تأیید نشد";
    let body = `مدرک ارائه‌شده برای ${MEMBER_PLACEHOLDER} مورد تأیید نیست. لطفاً جهت پیگیری علت رد مدارک به واحد منابع انسانی مراجعه نمائید.`;
    try {
      const s = await fetchInsuranceSettings();
      title = s.reject_notice_title || title;
      body = s.reject_notice_body || body;
    } catch {
      // تنظیمات در دسترس نبود؛ متن پیش‌فرض
    }
    setRejectText({
      title: title.split(MEMBER_PLACEHOLDER).join(name),
      body: body.split(MEMBER_PLACEHOLDER).join(name),
    });
    setRejectTarget(member);
  }

  // بارگذاری جزئیات (هنگام باز شدن یا تغییر شناسه و بعد از رد مدرک)
  function loadDetail() {
    fetchInsuranceRegistration(id)
      .then(setReg)
      .catch((e) =>
        setError(e.response?.data?.detail || "دریافت جزئیات با خطا مواجه شد."),
      );
  }
  useEffect(loadDetail, [id]);

  // رد مدرک عضو انتخاب‌شده: فایل حذف و اطلاعیه برای ثبت‌نام‌کننده فرستاده می‌شود
  async function handleReject() {
    const member = rejectTarget;
    setBusy(true);
    setError("");
    try {
      const res = await rejectInsuranceDocument(reg.id, member.id, {
        title: rejectText.title.trim(),
        body: rejectText.body.trim(),
      });
      setNotice(
        `مدرک ${res.member_name} رد شد و اطلاعیه برای ${reg.first_name} ${reg.last_name} ارسال شد.`,
      );
      setRejectTarget(null);
      loadDetail();
      onChanged?.();
    } catch (e) {
      setError(e.response?.data?.detail || "رد مدرک با خطا مواجه شد.");
    } finally {
      setBusy(false);
    }
  }

  // مدرک را از سرور می‌گیرد و با نام اصلی‌اش دانلود می‌کند
  async function openDoc(doc) {
    try {
      const blob = await downloadInsuranceDocument(doc.id);
      saveBlob(blob, doc.file_name);
    } catch {
      setError("دانلود مدرک با خطا مواجه شد.");
    }
  }

  // حذف ثبت‌نام پس از تأیید کاربر؛ در موفقیت به والد اطلاع می‌دهد تا فهرست تازه شود
  async function handleDelete() {
    if (
      !window.confirm(
        `ثبت‌نام «${reg.first_name} ${reg.last_name}» از فهرست و اکسل خارج شود؟ مدارک و سابقه محفوظ می‌مانند.`,
      )
    )
      return;
    setBusy(true);
    try {
      await deleteInsuranceRegistration(reg.id);
      onDeleted();
    } catch (e) {
      setError(e.response?.data?.detail || "حذف با خطا مواجه شد.");
      setBusy(false);
    }
  }

  return (
    <Dialog open onClose={onClose} fullWidth maxWidth="md">
      <DialogTitle>جزئیات ثبت‌نام</DialogTitle>
      <DialogContent dividers>
        {error && (
          <Alert severity="error" sx={{ mb: 2 }}>
            {error}
          </Alert>
        )}
        {notice && (
          <Alert
            severity="success"
            sx={{ mb: 2 }}
            onClose={() => setNotice("")}
          >
            {notice}
          </Alert>
        )}
        {reg && canManage && (
          <Coverage
            reg={reg}
            refresh={() => {
              loadDetail();
              onChanged?.();
            }}
          />
        )}
        {!reg ? (
          <CircularProgress size={24} />
        ) : (
          <>
            {/* مشخصات شخص اصلی به‌صورت جفت برچسب/مقدار */}
            <Grid container spacing={1.5} sx={{ mb: 2 }}>
              {[
                ["کد پرسنلی", reg.personnel_code],
                ["نام و نام خانوادگی", `${reg.first_name} ${reg.last_name}`],
                ["نام پدر", reg.father_name],
                ["تاریخ تولد", reg.birth_date],
                ["جنسیت", GENDER_LABEL[reg.gender]],
                ["وضعیت تاهل", MARITAL_LABEL[reg.marital_status]],
                ["کد ملی", reg.national_id],
                ["شماره شناسنامه", reg.birth_certificate_no],
                ["شماره تماس", reg.mobile_number],
                ["تاریخ استخدام", reg.employment_date],
                ["شماره بیمه", reg.insurance_no],
                ["کد بانک", reg.bank_code],
                ["شماره حساب", reg.account_number],
                ["شبا", reg.sheba],
                ["نوع حساب", reg.account_type],
                [
                  "صاحب حساب",
                  `${reg.account_owner} (${reg.account_owner_national_id})`,
                ],
                ["تاریخ ثبت", faDateTime(reg.submitted_at || reg.created_at)],
                [
                  "آخرین ویرایش",
                  reg.edited_at
                    ? faDateTime(reg.edited_at)
                    : reg.contract_id === 1
                      ? faDateTime(reg.updated_at)
                      : "—",
                ],
              ].map(([l, v]) => (
                <Grid item xs={6} md={4} key={l}>
                  <Typography variant="caption" color="text.secondary">
                    {l}
                  </Typography>
                  <Typography
                    variant="body2"
                    fontWeight={700}
                    sx={{ direction: "ltr", textAlign: "right" }}
                  >
                    {v ?? "—"}
                  </Typography>
                </Grid>
              ))}
            </Grid>
            <Typography fontWeight={700} sx={{ mb: 1 }}>
              اعضای خانواده ({reg.members.length.toLocaleString("fa-IR")})
            </Typography>
            {reg.members.length === 0 ? (
              <Typography variant="body2" color="text.secondary">
                عضوی ثبت نشده است.
              </Typography>
            ) : (
              <TableContainer>
                <Table size="small">
                  <TableHead>
                    <TableRow>
                      <TableCell>نسبت</TableCell>
                      <TableCell>نام</TableCell>
                      <TableCell>نام پدر</TableCell>
                      <TableCell>تاریخ تولد</TableCell>
                      <TableCell>کد ملی</TableCell>
                      <TableCell>تاهل</TableCell>
                      <TableCell>کفالت</TableCell>
                      <TableCell>مدرک</TableCell>
                    </TableRow>
                  </TableHead>
                  <TableBody>
                    {reg.members.map((m) => (
                      <TableRow key={m.id}>
                        <TableCell>
                          {RELATION_LABEL[m.member_type] || m.member_type}
                        </TableCell>
                        <TableCell>
                          {m.first_name} {m.last_name}
                        </TableCell>
                        <TableCell>{m.father_name}</TableCell>
                        <TableCell sx={{ direction: "ltr" }}>
                          {m.birth_date}
                        </TableCell>
                        <TableCell sx={{ direction: "ltr" }}>
                          {m.national_id}
                        </TableCell>
                        <TableCell>{MARITAL_LABEL[m.marital_status]}</TableCell>
                        <TableCell>
                          {m.kafala_status === "yes"
                            ? "تحت کفالت"
                            : m.kafala_status === "no"
                              ? "غیر تحت کفالت"
                              : "—"}
                        </TableCell>
                        {/* مدرک: دانلود و (با insurance.manage) رد؛ مدرک ردشده‌ای که هنوز جایگزین نشده با تراشه */}
                        <TableCell>
                          {m.document ? (
                            <Stack direction="row" spacing={0.5}>
                              <Button
                                size="small"
                                startIcon={<DownloadOutlinedIcon />}
                                onClick={() => openDoc(m.document)}
                              >
                                دانلود
                              </Button>
                              {canManage && (
                                <Button
                                  size="small"
                                  color="error"
                                  onClick={() => openReject(m)}
                                  disabled={busy}
                                >
                                  رد مدرک
                                </Button>
                              )}
                            </Stack>
                          ) : m.document_rejected_at ? (
                            <Chip
                              size="small"
                              color="error"
                              variant="outlined"
                              label="مدرک رد شده"
                            />
                          ) : (
                            "—"
                          )}
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </TableContainer>
            )}
          </>
        )}
      </DialogContent>
      <DialogActions sx={{ justifyContent: "space-between" }}>
        {canManage && reg ? (
          <Button
            color="error"
            startIcon={<DeleteOutlineOutlinedIcon />}
            onClick={handleDelete}
            disabled={busy}
          >
            خروج از فهرست
          </Button>
        ) : (
          <span />
        )}
        <Button onClick={onClose}>بستن</Button>
      </DialogActions>

      {/* تأیید رد مدرک با متن اطلاعیه‌ای که برای ثبت‌نام‌کننده فرستاده می‌شود */}
      <Dialog
        open={Boolean(rejectTarget)}
        onClose={() => !busy && setRejectTarget(null)}
        maxWidth="sm"
        fullWidth
      >
        <DialogTitle>رد مدرک</DialogTitle>
        <DialogContent dividers>
          <Typography variant="body2" sx={{ mb: 2 }}>
            مدرک{" "}
            <b>
              {rejectTarget?.first_name} {rejectTarget?.last_name}
            </b>{" "}
            بایگانی می‌شود و این اطلاعیه برای {reg?.first_name} {reg?.last_name}{" "}
            ارسال می‌شود. می‌توانید عنوان و متن را برای همین مورد ویرایش کنید:
          </Typography>
          <Stack spacing={2}>
            <TextField
              label="عنوان اطلاعیه"
              value={rejectText.title}
              onChange={(e) =>
                setRejectText({ ...rejectText, title: e.target.value })
              }
              inputProps={{ maxLength: 255 }}
              fullWidth
              disabled={busy}
            />
            <TextField
              label="متن اطلاعیه"
              value={rejectText.body}
              onChange={(e) =>
                setRejectText({ ...rejectText, body: e.target.value })
              }
              inputProps={{ maxLength: 2000 }}
              multiline
              minRows={3}
              fullWidth
              disabled={busy}
            />
          </Stack>
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setRejectTarget(null)} disabled={busy}>
            انصراف
          </Button>
          <Button
            color="error"
            variant="contained"
            onClick={handleReject}
            disabled={
              busy || !rejectText.title.trim() || !rejectText.body.trim()
            }
          >
            رد مدرک و ارسال اطلاعیه
          </Button>
        </DialogActions>
      </Dialog>
    </Dialog>
  );
}

// گزینه‌های فیلتر فهرست بر اساس وضعیت اعضا (مقدار = پارامتر member_filter در API)
const MEMBER_FILTERS = [
  { value: "", label: "همه‌ی ثبت‌نام‌ها" },
  { value: "non_dependent", label: "دارای عضو غیر تحت کفالت" },
  { value: "with_documents", label: "دارای مدرک کفالت" },
  { value: "rejected", label: "دارای مدرک ردشده" },
  { value: "left_unreviewed", label: "ترک کار — بررسی‌نشده" },
  { value: "left", label: "ترک کار — همه" },
];

/**
 * تب «ثبت‌نام‌ها»: نوار جستجو و فیلتر سایت، آمار (ثبت‌نام‌شده/فعال/نکرده)،
 * جدول صفحه‌بندی‌شده و دکمه‌ی خروجی Excel. کلیک روی هر سطر پنجره‌ی جزئیات را باز می‌کند.
 */
function RegistrationsTab({ canManage, period }) {
  const { refetchUser } = useAuth();
  const [searchParams] = useSearchParams();
  const [siteId, setSiteId] = useState(null);
  // فیلتر وضعیت (MEMBER_FILTERS)؛ لینک اعلان ترک کار (?filter=left) مستقیم «ترک کار — بررسی‌نشده» را باز می‌کند
  const [memberFilter, setMemberFilter] = useState(() =>
    searchParams.get("filter") === "left" ? "left_unreviewed" : "",
  );
  const [reviewingId, setReviewingId] = useState(null); // ثبت‌نامی که «بررسی شد» آن در حال ارسال است
  const [search, setSearch] = useState(""); // متن داخل فیلد جستجو
  // عبارتی که واقعاً به سرور فرستاده می‌شود: متن جست‌وجو با تأخیر ۳۰۰ میلی‌ثانیه (جست‌وجوی زنده)
  const query = useDebounced(search.trim(), 300);
  const [page, setPage] = useState(0);
  const [pageSize, setPageSize] = useState(25);
  const [data, setData] = useState(null);
  const [error, setError] = useState("");
  const [openId, setOpenId] = useState(null);
  const [exporting, setExporting] = useState(false);

  // دریافت فهرست با فیلترهای فعلی؛ شماره صفحه در UI صفرمبنا و در API یک‌مبنا است
  function load() {
    fetchInsuranceRegistrations({
      contract_id: period.id,
      search: query || undefined,
      site_id: siteId || undefined,
      member_filter: memberFilter || undefined,
      page: page + 1,
      page_size: pageSize,
    })
      .then(setData)
      .catch((e) =>
        setError(e.response?.data?.detail || "دریافت فهرست با خطا مواجه شد."),
      );
  }
  useEffect(load, [query, siteId, memberFilter, page, pageSize]);

  // «بررسی شد» هشدار ترک کار: فهرست و شمارنده‌ی منو (اطلاعات کاربر) بدون رفرش صفحه تازه می‌شوند
  async function handleReviewLeft(registrationId) {
    setReviewingId(registrationId);
    try {
      await reviewInsuranceLeft(registrationId);
      load();
      refetchUser().catch(() => {});
    } catch (e) {
      setError(e.response?.data?.detail || "ثبت بررسی با خطا مواجه شد.");
    } finally {
      setReviewingId(null);
    }
  }

  // دانلود Excel ثبت‌نام‌های سایت انتخاب‌شده (یا همه‌ی سایت‌های مجاز)
  async function handleExport() {
    setExporting(true);
    try {
      const blob = await downloadInsuranceExport(siteId, period.id);
      saveBlob(
        blob,
        `insurance_export_${new Date().toISOString().slice(0, 10)}.xlsx`,
      );
    } catch {
      setError("خروجی Excel با خطا مواجه شد.");
    } finally {
      setExporting(false);
    }
  }

  return (
    <Box>
      {/* نوار فیلتر: همه‌ی فیلدها small (۴۰px) و دکمه هم‌قد آن‌ها؛ هم‌ترازی وسط */}
      <Stack
        direction={{ xs: "column", sm: "row" }}
        spacing={1.5}
        alignItems={{ xs: "stretch", sm: "flex-end" }}
        flexWrap="wrap"
        useFlexGap
        sx={{ mb: 2 }}
      >
        <SearchField
          placeholder="جست‌وجوی نام، کد پرسنلی یا کد ملی…"
          value={search}
          onChange={(text) => (setSearch(text), setPage(0))}
          size="small"
          fullWidth={false}
          sx={{ minWidth: 260, flexGrow: 1 }}
        />
        <SiteFilterSelect
          value={siteId}
          permission="insurance.view"
          onChange={(v) => (setSiteId(v), setPage(0))}
          size="small"
        />
        <TextField
          select
          size="small"
          label="وضعیت"
          value={memberFilter}
          onChange={(e) => (setMemberFilter(e.target.value), setPage(0))}
          sx={{ minWidth: 200 }}
        >
          {MEMBER_FILTERS.map((f) => (
            <MenuItem key={f.value} value={f.value}>
              {f.label}
            </MenuItem>
          ))}
        </TextField>
        <Box sx={{ flex: 1 }} />
        <Button
          variant="contained"
          color="success"
          startIcon={
            exporting ? (
              <CircularProgress size={16} color="inherit" />
            ) : (
              <DownloadOutlinedIcon />
            )
          }
          onClick={handleExport}
          disabled={exporting}
          sx={{ height: 40, whiteSpace: "nowrap" }}
        >
          خروجی Excel
        </Button>
      </Stack>
      {/* هشدار ترک کار: پرسنل ترک‌کارِ دارای ثبت‌نام که هنوز بررسی نشده‌اند (ثبت‌نامشان حذف نمی‌شود) */}
      {data?.left_alert_count > 0 && memberFilter !== "left_unreviewed" && (
        <Alert
          severity="warning"
          sx={{ mb: 1.5 }}
          action={
            <Button
              color="inherit"
              size="small"
              onClick={() => (setMemberFilter("left_unreviewed"), setPage(0))}
            >
              نمایش
            </Button>
          }
        >
          ترک کار {data.left_alert_count.toLocaleString("fa-IR")} نفر از پرسنل
          دارای بیمه تکمیلی ثبت شده و هنوز بررسی نشده است. ثبت‌نام آن‌ها حذف
          نشده و در خروجی Excel هم هست.
        </Alert>
      )}
      {/* آمار کلی (مستقل از جستجو) */}
      {data && (
        <Stack direction="row" gap={1} flexWrap="wrap" sx={{ mb: 1.5 }}>
          <Chip
            label={`ثبت‌نام‌شده: ${data.registered.toLocaleString("fa-IR")}`}
            color="success"
            size="small"
          />
          <Chip
            label={`پرسنل فعال: ${data.eligible.toLocaleString("fa-IR")}`}
            size="small"
          />
          <Chip
            label={`ثبت‌نام‌نکرده: ${Math.max(data.eligible - data.active_registered, 0).toLocaleString("fa-IR")}`}
            color="warning"
            size="small"
          />
        </Stack>
      )}
      {error && (
        <Alert severity="error" sx={{ mb: 2 }}>
          {error}
        </Alert>
      )}
      {!data ? (
        <CircularProgress size={24} />
      ) : (
        <TableContainer
          component={Card}
          variant="outlined"
          sx={{ borderRadius: 2 }}
        >
          <Table size="small">
            <TableHead>
              <TableRow>
                <TableCell>کد پرسنلی</TableCell>
                <TableCell>نام</TableCell>
                <TableCell>نام خانوادگی</TableCell>
                <TableCell>کد ملی</TableCell>
                <TableCell>موبایل</TableCell>
                <TableCell>سایت / واحد</TableCell>
                <TableCell align="center">اعضا</TableCell>
                <TableCell align="center">مدارک</TableCell>
                <TableCell>وضعیت</TableCell>
                <TableCell>ثبت و آخرین ویرایش</TableCell>
                <TableCell align="center">عملیات</TableCell>
              </TableRow>
            </TableHead>
            <TableBody>
              {data.items.length === 0 && (
                <TableRow>
                  <TableCell
                    colSpan={11}
                    align="center"
                    sx={{ color: "text.secondary", py: 4 }}
                  >
                    ثبت‌نامی یافت نشد.
                  </TableCell>
                </TableRow>
              )}
              {data.items.map((r) => (
                <TableRow key={r.id} hover>
                  <TableCell sx={{ direction: "ltr" }}>
                    {r.personnel_code}
                  </TableCell>
                  <TableCell>{r.first_name}</TableCell>
                  <TableCell>{r.last_name}</TableCell>
                  <TableCell sx={{ direction: "ltr" }}>
                    {r.national_id}
                  </TableCell>
                  <TableCell sx={{ direction: "ltr" }}>
                    {r.mobile_number}
                  </TableCell>
                  <TableCell>
                    {r.site_name}
                    {r.department_name ? ` / ${r.department_name}` : ""}
                  </TableCell>
                  <TableCell align="center">
                    {r.members_count.toLocaleString("fa-IR")}
                  </TableCell>
                  <TableCell align="center">
                    {r.documents_count.toLocaleString("fa-IR")}
                  </TableCell>
                  {/* تعداد اعضای غیر تحت کفالت و مدارک ردشده */}
                  <TableCell>
                    <Stack
                      direction="row"
                      spacing={0.5}
                      flexWrap="wrap"
                      useFlexGap
                    >
                      {r.non_dependent_count > 0 && (
                        <Chip
                          size="small"
                          variant="outlined"
                          label={`غیر تحت کفالت: ${r.non_dependent_count.toLocaleString("fa-IR")}`}
                        />
                      )}
                      {r.rejected_documents_count > 0 && (
                        <Chip
                          size="small"
                          color="error"
                          variant="outlined"
                          label={`مدرک ردشده: ${r.rejected_documents_count.toLocaleString("fa-IR")}`}
                        />
                      )}
                      {/* ترک کار: برچسب قرمز؛ تا «بررسی شد» نخورده در شمارنده‌ی منو حساب می‌شود */}
                      {!r.employee_active && (
                        <Chip
                          size="small"
                          color="error"
                          label={
                            r.employee_left_at
                              ? `ترک کار (${faDate(r.employee_left_at)})`
                              : "ترک کار"
                          }
                        />
                      )}
                      {!r.employee_active && !r.left_reviewed_at && (
                        <Button
                          size="small"
                          variant="outlined"
                          color="error"
                          onClick={() => handleReviewLeft(r.id)}
                          disabled={reviewingId === r.id}
                          sx={{ py: 0, minHeight: 24 }}
                        >
                          بررسی شد
                        </Button>
                      )}
                    </Stack>
                  </TableCell>
                  <TableCell>
                    {faDateTime(r.created_at)}
                    {r.edited_at && (
                      <Typography variant="caption" display="block">
                        ویرایش {faDateTime(r.edited_at)}
                      </Typography>
                    )}
                  </TableCell>
                  <TableCell align="center">
                    <IconButton
                      size="small"
                      onClick={() => setOpenId(r.id)}
                      aria-label="جزئیات"
                    >
                      <VisibilityOutlinedIcon fontSize="small" />
                    </IconButton>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
          <TablePagination
            component="div"
            count={data.total}
            page={page}
            onPageChange={(_, p) => setPage(p)}
            rowsPerPage={pageSize}
            onRowsPerPageChange={(e) => (
              setPageSize(Number(e.target.value)),
              setPage(0)
            )}
            rowsPerPageOptions={[25, 50, 100]}
            labelRowsPerPage="تعداد در صفحه"
            labelDisplayedRows={({ from, to, count }) =>
              `${from}–${to} از ${count}`
            }
          />
        </TableContainer>
      )}
      {openId && (
        <RegistrationDialog
          id={openId}
          canManage={canManage}
          onClose={() => setOpenId(null)}
          onChanged={load}
          onDeleted={() => {
            setOpenId(null);
            load();
          }}
        />
      )}
    </Box>
  );
}

// تاریخ و ساعت شمسی کوتاه برای فهرست بازه‌ها
const faDateTime = (iso) =>
  iso
    ? new Date(iso).toLocaleString("fa-IR", {
        year: "numeric",
        month: "2-digit",
        day: "2-digit",
        hour: "2-digit",
        minute: "2-digit",
      })
    : "—";

/**
 * تب «ثبت‌نام اختصاصی»: باز کردن ثبت‌نام/ویرایش برای افراد خاص در یک بازه‌ی زمانی، حتی وقتی ثبت‌نام سایتشان بسته
 * است (insurance.manage برای سایت آن پرسنل). فهرست بازه‌های جاری و آینده با حذف.
 */
function GrantsTab({ period }) {
  const [page, setPage] = useState(1);
  const [items, setItems] = useState(null);
  const [showPast, setShowPast] = useState(false);
  const [employee, setEmployee] = useState(null);
  const [startsAt, setStartsAt] = useState(() => new Date());
  const [endsAt, setEndsAt] = useState(
    () => new Date(Date.now() + 7 * 24 * 3600 * 1000),
  );
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [success, setSuccess] = useState("");
  const [formKey, setFormKey] = useState(0); // با هر ثبت موفق فرم از نو ساخته می‌شود

  function load() {
    fetchInsuranceGrants(showPast, period.id, page)
      .then(setItems)
      .catch((e) =>
        setError(e.response?.data?.detail || "دریافت فهرست با خطا مواجه شد."),
      );
  }
  useEffect(load, [showPast, page]);

  async function handleAdd() {
    setError("");
    setSuccess("");
    setBusy(true);
    try {
      await addInsuranceGrant({
        contract_id: period.id,
        employee_id: employee.id,
        starts_at: startsAt.toISOString(),
        ends_at: endsAt.toISOString(),
        note: note.trim() || null,
      });
      setSuccess(`ثبت‌نام برای ${employee.label} در بازه‌ی انتخاب‌شده باز شد.`);
      setEmployee(null);
      setNote("");
      setStartsAt(new Date());
      setEndsAt(new Date(Date.now() + 7 * 24 * 3600 * 1000));
      setFormKey((k) => k + 1);
      if (page === 1) load();
      else setPage(1);
    } catch (e) {
      setError(e.response?.data?.detail || "ثبت بازه با خطا مواجه شد.");
    } finally {
      setBusy(false);
    }
  }

  async function handleDelete(id) {
    setError("");
    try {
      await deleteInsuranceGrant(id);
      load();
    } catch (e) {
      setError(e.response?.data?.detail || "حذف بازه با خطا مواجه شد.");
    }
  }

  return (
    <Stack spacing={2}>
      <Card variant="outlined" sx={{ borderRadius: 2, p: 3 }}>
        <Typography fontWeight={700} sx={{ mb: 0.5 }}>
          باز کردن ثبت‌نام برای یک پرسنل
        </Typography>
        <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
          در این بازه، پرسنل انتخاب‌شده می‌تواند ثبت‌نام کند یا ثبت‌نام قبلی‌اش
          را ویرایش کند (عضو اضافه/حذف، مدرک)، حتی اگر ثبت‌نام سایتش بسته باشد.
          بعد از پایان بازه دوباره فقط اطلاعاتش را می‌بیند.
        </Typography>
        <Stack spacing={2} key={formKey}>
          <EmployeeSearchField
            label="پرسنل"
            value={employee}
            onChange={setEmployee}
            sx={{ maxWidth: 420 }}
          />
          <Stack direction={{ xs: "column", md: "row" }} spacing={2}>
            <JalaliDateTimePicker
              label="از"
              value={startsAt}
              onChange={setStartsAt}
            />
            <JalaliDateTimePicker
              label="تا"
              value={endsAt}
              onChange={setEndsAt}
            />
          </Stack>
          <TextField
            size="small"
            label="توضیح (اختیاری)"
            value={note}
            onChange={(e) => setNote(e.target.value)}
            inputProps={{ maxLength: 300 }}
            sx={{ maxWidth: 420 }}
          />
          {error && <Alert severity="error">{error}</Alert>}
          {success && <Alert severity="success">{success}</Alert>}
          <Box>
            <Button
              variant="contained"
              startIcon={<AddOutlinedIcon />}
              onClick={handleAdd}
              disabled={busy || !employee}
              sx={{ height: 40 }}
            >
              باز کردن ثبت‌نام
            </Button>
          </Box>
        </Stack>
      </Card>

      <Card variant="outlined" sx={{ borderRadius: 2, p: 3 }}>
        <Stack
          direction="row"
          alignItems="center"
          justifyContent="space-between"
          sx={{ mb: 1.5 }}
        >
          <Typography fontWeight={700}>بازه‌های ثبت‌نام اختصاصی</Typography>
          <FormControlLabel
            control={
              <Switch
                size="small"
                checked={showPast}
                onChange={(e) => {
                  setPage(1);
                  setShowPast(e.target.checked);
                }}
              />
            }
            label="نمایش بازه‌های گذشته"
          />
        </Stack>
        {!items ? (
          <CircularProgress size={24} />
        ) : items.length === 0 ? (
          <Typography variant="body2" color="text.secondary">
            بازه‌ای ثبت نشده است.
          </Typography>
        ) : (
          <TableContainer>
            <Table size="small">
              <TableHead>
                <TableRow>
                  <TableCell>پرسنل</TableCell>
                  <TableCell>سایت</TableCell>
                  <TableCell>از</TableCell>
                  <TableCell>تا</TableCell>
                  <TableCell>وضعیت</TableCell>
                  <TableCell>توضیح</TableCell>
                  <TableCell align="center">حذف</TableCell>
                </TableRow>
              </TableHead>
              <TableBody>
                {items.slice(0, 25).map((g) => {
                  const past = new Date(g.ends_at) <= new Date();
                  return (
                    <TableRow key={g.id}>
                      <TableCell>
                        {g.first_name} {g.last_name} ({g.personnel_code})
                      </TableCell>
                      <TableCell>{g.site_name || "—"}</TableCell>
                      <TableCell>{faDateTime(g.starts_at)}</TableCell>
                      <TableCell>{faDateTime(g.ends_at)}</TableCell>
                      <TableCell>
                        <Chip
                          size="small"
                          color={
                            g.is_current ? "success" : past ? "default" : "info"
                          }
                          label={
                            g.is_current
                              ? "باز"
                              : past
                                ? "پایان‌یافته"
                                : "آینده"
                          }
                        />
                      </TableCell>
                      <TableCell>{g.note || "—"}</TableCell>
                      <TableCell align="center">
                        <IconButton
                          size="small"
                          color="error"
                          onClick={() => handleDelete(g.id)}
                          aria-label="حذف"
                        >
                          <DeleteOutlineOutlinedIcon fontSize="small" />
                        </IconButton>
                      </TableCell>
                    </TableRow>
                  );
                })}
              </TableBody>
            </Table>
          </TableContainer>
        )}
        {(page > 1 || items?.length > 25) && (
          <Stack direction="row" alignItems="center">
            <Button disabled={page === 1} onClick={() => setPage(page - 1)}>
              قبلی
            </Button>
            {page.toLocaleString("fa-IR")}
            <Button
              disabled={!items || items.length <= 25}
              onClick={() => setPage(page + 1)}
            >
              بعدی
            </Button>
          </Stack>
        )}
      </Card>
    </Stack>
  );
}

/**
 * تب «تنظیمات»: کلید فعال/غیرفعال به‌ازای هر سایت (ذخیره‌ی فوری؛ فقط سایت‌های با insurance.manage)، ویرایشگر جدول نرخ
 * (عناوین ستون‌ها و سطرها با جابه‌جایی/حذف/افزودن)، ویرایشگر نکات و پیش‌نمایش
 * زنده؛ جدول و نکات با دکمه‌ی ذخیره ارسال می‌شوند.
 */
function SettingsTab({ hasLegacy }) {
  const [settings, setSettings] = useState(null);
  const [siteStatuses, setSiteStatuses] = useState(null); // [{ site_id, site_name, enabled }]
  const [saving, setSaving] = useState(false);
  const [message, setMessage] = useState(null);

  useEffect(() => {
    fetchInsuranceSettings()
      .then(setSettings)
      .catch(() =>
        setMessage({
          severity: "error",
          text: "دریافت تنظیمات با خطا مواجه شد.",
        }),
      );
    if (hasLegacy) fetchInsuranceSiteStatuses()
      .then(setSiteStatuses)
      .catch(() => setSiteStatuses([]));
  }, [hasLegacy]);

  // فعال/غیرفعال کردن ثبت‌نام یک سایت؛ فهرست با پاسخ سرور جایگزین می‌شود
  async function toggleSite(siteId, enabled) {
    setSaving(true);
    setMessage(null);
    try {
      setSiteStatuses(await setInsuranceSiteEnabled(siteId, enabled));
      setMessage({
        severity: "success",
        text: enabled
          ? "ثبت‌نام این سایت فعال شد."
          : "ثبت‌نام این سایت غیرفعال شد.",
      });
    } catch (e) {
      setMessage({
        severity: "error",
        text: e.response?.data?.detail || "ذخیره با خطا مواجه شد.",
      });
    } finally {
      setSaving(false);
    }
  }

  // بخشی از تنظیمات را به سرور می‌فرستد و state را با پاسخ کامل سرور جایگزین می‌کند
  async function save(patch, successText) {
    setSaving(true);
    setMessage(null);
    try {
      const updated = await updateInsuranceSettings(patch);
      // Preserve unsaved edits in other sections.
      setSettings((prev) => ({
        ...prev,
        ...Object.fromEntries(Object.keys(patch).map((key) => [key, updated[key]])),
      }));
      setMessage({ severity: "success", text: successText });
    } catch (e) {
      setMessage({
        severity: "error",
        text: e.response?.data?.detail || "ذخیره با خطا مواجه شد.",
      });
    } finally {
      setSaving(false);
    }
  }

  if (!settings)
    return message ? (
      <Alert severity={message.severity}>{message.text}</Alert>
    ) : (
      <CircularProgress size={24} />
    );
  // مدیر یک یا چند سایت (نه همه): تنظیمات مشترک فقط خواندنی؛ فقط کلید فعال/غیرفعال سایت‌های خودش
  const readOnly = settings.editable === false;
  // توابع کمکی ویرایش جدول نرخ و نکات در state محلی (بدون ارسال به سرور)
  const table = settings.rate_table;
  const setTable = (next) => setSettings({ ...settings, rate_table: next });
  const setRow = (i, key, value) =>
    setTable({
      ...table,
      rows: table.rows.map((r, j) => (j === i ? { ...r, [key]: value } : r)),
    });
  // جابه‌جایی سطر i با سطر قبلی (dir=-1) یا بعدی (dir=+1)
  const moveRow = (i, dir) => {
    const rows = [...table.rows];
    const j = i + dir;
    if (j < 0 || j >= rows.length) return;
    [rows[i], rows[j]] = [rows[j], rows[i]];
    setTable({ ...table, rows });
  };
  const notes = settings.notes;
  const setNotes = (next) => setSettings({ ...settings, notes: next });
  const moveNote = (i, dir) => {
    const arr = [...notes];
    const j = i + dir;
    if (j < 0 || j >= arr.length) return;
    [arr[i], arr[j]] = [arr[j], arr[i]];
    setNotes(arr);
  };

  return (
    <Stack spacing={3}>
      {message && <Alert severity={message.severity}>{message.text}</Alert>}

      {/* کلید فعال/غیرفعال به‌ازای هر سایت؛ هر تغییر بلافاصله ذخیره می‌شود */}
      {hasLegacy && (<Card variant="outlined" sx={{ borderRadius: 2, p: 3 }}>
        <Typography fontWeight={700} sx={{ mb: 0.5 }}>
          ثبت‌نام عمومی دوره اولیه به تفکیک سایت
        </Typography>
        <Typography variant="body2" color="text.secondary" sx={{ mb: 1.5 }}>
          این کلیدها فقط تا پیش از آغاز ثبت‌نام قرارداد جدید در هر سایت اثر
          دارند. مهلت قراردادهای جدید از روی تقویم تعیین می‌شود.
        </Typography>
        {siteStatuses === null ? (
          <CircularProgress size={20} />
        ) : siteStatuses.length === 0 ? (
          <Typography variant="body2" color="text.secondary">
            سایتی برای مدیریت در دسترس شما نیست.
          </Typography>
        ) : (
          <Stack spacing={0.5}>
            {siteStatuses.map((s) => (
              <FormControlLabel
                key={s.site_id}
                control={
                  <Switch
                    checked={s.enabled}
                    disabled={saving}
                    onChange={(e) => toggleSite(s.site_id, e.target.checked)}
                  />
                }
                label={
                  <Typography>
                    {s.site_name}{" "}
                    <Typography
                      component="span"
                      variant="caption"
                      color={s.enabled ? "success.main" : "text.secondary"}
                    >
                      ({s.enabled ? "فعال" : "غیرفعال"})
                    </Typography>
                  </Typography>
                }
              />
            ))}
          </Stack>
        )}
      </Card>)}

      {readOnly ? (
        <>
          <Alert severity="info">
            جدول نرخ، توضیحات و متن اطلاعیه‌ها بین همه‌ی سایت‌ها مشترک است و
            فقط کسی که مجوز «تنظیمات بیمه تکمیلی» را برای همه‌ی سایت‌ها دارد
            می‌تواند آن‌ها را تغییر دهد. شما فعال/غیرفعال بودن ثبت‌نام سایت‌های
            خودتان را تنظیم می‌کنید.
          </Alert>
          <Card variant="outlined" sx={{ borderRadius: 2, p: 3 }}>
            <Typography fontWeight={700} sx={{ mb: 1.5 }}>
              جدول نرخ و توضیحات (همان‌طور که پرسنل می‌بینند)
            </Typography>
            <InsuranceRateInfo rateTable={table} notes={notes} />
          </Card>
        </>
      ) : (
        <>
          <Card variant="outlined" sx={{ borderRadius: 2, p: { xs: 2, sm: 3 } }}>
            <Typography fontWeight={700} sx={{ mb: 1 }}>
              اطلاعیه نتیجه درخواست تغییرات بیمه
            </Typography>
            <Typography variant="body2" color="text.secondary">
              این پیام‌ها برای همه سایت‌ها مشترک‌اند. در عنوان و متن می‌توانید از
              {" {نام پرسنل}، {قرارداد}، {نوع درخواست} و {پاسخ منابع انسانی} "}
              استفاده کنید. با خالی گذاشتن هر فیلد و ذخیره، مقدار پیش‌فرض آن برمی‌گردد.
            </Typography>
            {["approved", "rejected"].map((state) => {
              const approved = state === "approved";
              const label = approved ? "تأیید" : "رد";
              const titleKey = "change_" + state + "_title";
              const bodyKey = "change_" + state + "_body";
              return (
                <Stack key={state} spacing={2} sx={{ mt: 3 }}>
                  <Typography fontWeight={700} color={approved ? "success.main" : "error.main"}>
                    {label} درخواست
                  </Typography>
                  <TextField
                    label={"عنوان اطلاعیه " + label}
                    value={settings[titleKey] || ""}
                    onChange={(e) => setSettings({ ...settings, [titleKey]: e.target.value })}
                    inputProps={{ maxLength: 255 }}
                    disabled={saving}
                    fullWidth
                  />
                  <TextField
                    label={"متن اطلاعیه " + label}
                    value={settings[bodyKey] || ""}
                    onChange={(e) => setSettings({ ...settings, [bodyKey]: e.target.value })}
                    inputProps={{ maxLength: 2000 }}
                    helperText={approved ? "برای درج تاریخ و ساعت پایان مهلت از {مهلت ویرایش} استفاده کنید." : undefined}
                    disabled={saving}
                    multiline
                    minRows={3}
                    fullWidth
                  />
                </Stack>
              );
            })}
            <Button
              variant="contained"
              sx={{ mt: 2 }}
              startIcon={<SaveOutlinedIcon />}
              disabled={saving}
              onClick={() => save({
                change_approved_title: settings.change_approved_title,
                change_approved_body: settings.change_approved_body,
                change_rejected_title: settings.change_rejected_title,
                change_rejected_body: settings.change_rejected_body,
              }, "اطلاعیه‌های نتیجه درخواست تغییرات بیمه ذخیره شدند.")}
            >
              ذخیره اطلاعیه‌های تأیید و رد
            </Button>
          </Card>

          {/* ویرایشگر جدول نرخ: عناوین ستون‌ها + یک ردیف ورودی به ازای هر بازه‌ی سنی */}
          <Card variant="outlined" sx={{ borderRadius: 2, p: 3 }}>
            <Typography fontWeight={700} sx={{ mb: 0.5 }}>
              جدول نرخ حق بیمه تکمیلی پرسنل
            </Typography>
            <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
              همان‌طور که در بخش ۴ فرم ثبت‌نام به پرسنل نمایش داده می‌شود. مبالغ
              عدد بدون جداکننده.
            </Typography>
            <Alert severity="info" sx={{ mb: 2 }}>
              ستون «مبلغ حق بیمه» خروجی Excel از همین جدول و سن هر نفر (در روز
              گرفتن خروجی) محاسبه می‌شود: شخص اصلی و اعضای تحت تکفل با نرخ «تحت
              تکفل»، اعضای غیر تحت تکفل با نرخ «غیر تحت تکفل». «سن از / تا» (سال
              کامل) را اگر خالی بگذارید از متن بازه حدس زده می‌شود (مثلاً «۱ تا
              ۶۰ سال» یا «بالاتر از ۷۱ سال»).
            </Alert>
            <Grid container spacing={1.5} sx={{ mb: 2 }}>
              <Grid item xs={6} md={3}>
                <TextField
                  size="small"
                  fullWidth
                  label="عنوان ستون سن"
                  value={table.age_header}
                  onChange={(e) =>
                    setTable({ ...table, age_header: e.target.value })
                  }
                />
              </Grid>
              <Grid item xs={6} md={3}>
                <TextField
                  size="small"
                  fullWidth
                  label="واحد"
                  value={table.unit}
                  onChange={(e) => setTable({ ...table, unit: e.target.value })}
                />
              </Grid>
              <Grid item xs={6} md={3}>
                <TextField
                  size="small"
                  fullWidth
                  label="عنوان ستون غیر تحت تکفل"
                  value={table.non_dependent_header}
                  onChange={(e) =>
                    setTable({ ...table, non_dependent_header: e.target.value })
                  }
                />
              </Grid>
              <Grid item xs={6} md={3}>
                <TextField
                  size="small"
                  fullWidth
                  label="عنوان ستون تحت تکفل"
                  value={table.dependent_header}
                  onChange={(e) =>
                    setTable({ ...table, dependent_header: e.target.value })
                  }
                />
              </Grid>
            </Grid>
            <Stack spacing={1.5}>
              {table.rows.map((row, i) => (
                // دکمه‌های جابه‌جایی/حذف با پایین فیلدها (که برچسب بالای خود دارند) هم‌تراز می‌شوند
                <Stack
                  key={i}
                  direction="row"
                  spacing={1}
                  alignItems="flex-end"
                  flexWrap="wrap"
                  useFlexGap
                >
                  <TextField
                    size="small"
                    label="بازه سنی"
                    value={row.age_label}
                    onChange={(e) => setRow(i, "age_label", e.target.value)}
                    sx={{ minWidth: 180 }}
                  />
                  <TextField
                    size="small"
                    label="سن از"
                    type="number"
                    value={row.age_from ?? ""}
                    onChange={(e) => setRow(i, "age_from", e.target.value)}
                    inputProps={{ dir: "ltr", min: 0 }}
                    placeholder="خودکار"
                    sx={{ width: 90 }}
                  />
                  <TextField
                    size="small"
                    label="سن تا"
                    type="number"
                    value={row.age_to ?? ""}
                    onChange={(e) => setRow(i, "age_to", e.target.value)}
                    inputProps={{ dir: "ltr", min: 0 }}
                    placeholder="بی‌انتها"
                    sx={{ width: 90 }}
                  />
                  <TextField
                    size="small"
                    label="غیر تحت تکفل"
                    type="number"
                    value={row.non_dependent}
                    onChange={(e) => setRow(i, "non_dependent", e.target.value)}
                    inputProps={{ dir: "ltr", min: 0 }}
                    sx={{ width: 170 }}
                  />
                  <TextField
                    size="small"
                    label="تحت تکفل"
                    type="number"
                    value={row.dependent}
                    onChange={(e) => setRow(i, "dependent", e.target.value)}
                    inputProps={{ dir: "ltr", min: 0 }}
                    sx={{ width: 170 }}
                  />
                  <Button
                    size="small"
                    onClick={() => moveRow(i, -1)}
                    disabled={i === 0}
                  >
                    ▲
                  </Button>
                  <Button
                    size="small"
                    onClick={() => moveRow(i, 1)}
                    disabled={i === table.rows.length - 1}
                  >
                    ▼
                  </Button>
                  <IconButton
                    size="small"
                    color="error"
                    onClick={() =>
                      setTable({
                        ...table,
                        rows: table.rows.filter((_, j) => j !== i),
                      })
                    }
                    disabled={table.rows.length <= 1}
                  >
                    <DeleteOutlineOutlinedIcon fontSize="small" />
                  </IconButton>
                </Stack>
              ))}
            </Stack>
            <Button
              size="small"
              startIcon={<AddOutlinedIcon />}
              sx={{ mt: 1.5 }}
              onClick={() =>
                setTable({
                  ...table,
                  rows: [
                    ...table.rows,
                    { age_label: "", non_dependent: 0, dependent: 0 },
                  ],
                })
              }
            >
              افزودن ردیف
            </Button>
          </Card>

          {/* ویرایشگر نکات: هر نکته یک فیلد چندخطی با جابه‌جایی و حذف */}
          <Card variant="outlined" sx={{ borderRadius: 2, p: 3 }}>
            <Typography fontWeight={700} sx={{ mb: 0.5 }}>
              توضیحات زیر جدول (باکس آبی)
            </Typography>
            <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
              هر نکته یک ردیف. برای پررنگ کردن بخشی از متن آن را بین دو ستاره
              بگذارید: **متن**؛ برای زیرخط: __متن__.
            </Typography>
            <Stack spacing={1.5}>
              {notes.map((n, i) => (
                <Stack
                  key={i}
                  direction="row"
                  spacing={1}
                  alignItems="flex-start"
                >
                  <TextField
                    size="small"
                    fullWidth
                    multiline
                    value={n}
                    onChange={(e) =>
                      setNotes(
                        notes.map((x, j) => (j === i ? e.target.value : x)),
                      )
                    }
                    inputProps={{ maxLength: 500 }}
                  />
                  <Button
                    size="small"
                    onClick={() => moveNote(i, -1)}
                    disabled={i === 0}
                  >
                    ▲
                  </Button>
                  <Button
                    size="small"
                    onClick={() => moveNote(i, 1)}
                    disabled={i === notes.length - 1}
                  >
                    ▼
                  </Button>
                  <IconButton
                    size="small"
                    color="error"
                    onClick={() => setNotes(notes.filter((_, j) => j !== i))}
                  >
                    <DeleteOutlineOutlinedIcon fontSize="small" />
                  </IconButton>
                </Stack>
              ))}
            </Stack>
            <Button
              size="small"
              startIcon={<AddOutlinedIcon />}
              sx={{ mt: 1.5 }}
              onClick={() => setNotes([...notes, ""])}
            >
              افزودن نکته
            </Button>
          </Card>

          {/* پیش‌نمایش زنده با همان کامپوننتی که در فرم پرسنل استفاده می‌شود */}
          <Card variant="outlined" sx={{ borderRadius: 2, p: 3 }}>
            <Typography fontWeight={700} sx={{ mb: 1.5 }}>
              پیش‌نمایش (همان‌طور که پرسنل می‌بینند)
            </Typography>
            <InsuranceRateInfo rateTable={table} notes={notes} />
          </Card>

          <Box>
            <Button
              variant="contained"
              startIcon={
                saving ? (
                  <CircularProgress size={16} color="inherit" />
                ) : (
                  <SaveOutlinedIcon />
                )
              }
              disabled={saving}
              onClick={() =>
                save(
                  { rate_table: table, notes },
                  "جدول نرخ و توضیحات ذخیره شد.",
                )
              }
            >
              ذخیره جدول و توضیحات
            </Button>
          </Box>

          {/* متن پیش‌فرض اطلاعیه‌ی رد مدرک؛ در پنجره‌ی رد هر مورد هم قابل ویرایش است */}
          <Card variant="outlined" sx={{ borderRadius: 2, p: 3 }}>
            <Typography fontWeight={700} sx={{ mb: 0.5 }}>
              اطلاعیه‌ی رد مدرک
            </Typography>
            <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
              وقتی مدرک یک عضو رد می‌شود، این اطلاعیه (همراه نوتیف) برای
              ثبت‌نام‌کننده فرستاده می‌شود. عبارت <b>{MEMBER_PLACEHOLDER}</b> با
              نام و نام خانوادگی آن عضو جایگزین می‌شود. متن خالی یعنی متن
              پیش‌فرض.
            </Typography>
            <Stack spacing={2}>
              <TextField
                label="عنوان اطلاعیه"
                value={settings.reject_notice_title || ""}
                onChange={(e) =>
                  setSettings({
                    ...settings,
                    reject_notice_title: e.target.value,
                  })
                }
                inputProps={{ maxLength: 255 }}
                fullWidth
              />
              <TextField
                label="متن اطلاعیه"
                value={settings.reject_notice_body || ""}
                onChange={(e) =>
                  setSettings({
                    ...settings,
                    reject_notice_body: e.target.value,
                  })
                }
                inputProps={{ maxLength: 2000 }}
                multiline
                minRows={3}
                fullWidth
              />
            </Stack>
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
              disabled={saving}
              onClick={() =>
                save(
                  {
                    reject_notice_title: settings.reject_notice_title || "",
                    reject_notice_body: settings.reject_notice_body || "",
                  },
                  "متن اطلاعیه‌ی رد مدرک ذخیره شد.",
                )
              }
            >
              ذخیره متن اطلاعیه
            </Button>
          </Card>

          {/* راهنمای «پیگیری فاکتورهای ارسالی» که پرسنل در صفحه‌ی بیمه تکمیلی می‌بینند (/insurance/invoices) */}
          <Card variant="outlined" sx={{ borderRadius: 2, p: 3 }}>
            <Typography fontWeight={700} sx={{ mb: 0.5 }}>
              راهنمای پیگیری فاکتورهای ارسالی
            </Typography>
            <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
              این متن در کارت «پیگیری فاکتورهای ارسالی» صفحه‌ی بیمه تکمیلی پرسنل
              نمایش داده می‌شود. خط‌ها و پاراگراف‌ها همان‌طور که می‌نویسید
              می‌مانند. برای لینک، آدرس را مستقیم بنویسید (
              <b dir="ltr">https://...</b>) یا با متن دلخواه:{" "}
              <b dir="ltr">[سامانه‌ی بیمه](https://example.com)</b>. متن خالی
              یعنی پرسنل پیام «هنوز نوشته نشده» می‌بینند.
            </Typography>
            <TextField
              label="متن راهنما"
              value={settings.invoice_guide || ""}
              onChange={(e) =>
                setSettings({ ...settings, invoice_guide: e.target.value })
              }
              inputProps={{ maxLength: 20000 }}
              multiline
              minRows={8}
              fullWidth
            />
            {(settings.invoice_guide || "").trim() && (
              <Box
                sx={{ mt: 2, p: 2, borderRadius: 2, bgcolor: "action.hover" }}
              >
                <Typography
                  variant="caption"
                  color="text.secondary"
                  display="block"
                  sx={{ mb: 1 }}
                >
                  پیش‌نمایش (همان‌طور که پرسنل می‌بینند)
                </Typography>
                <Typography
                  component="div"
                  sx={{
                    whiteSpace: "pre-line",
                    lineHeight: 2,
                    overflowWrap: "anywhere",
                  }}
                >
                  <LinkifiedText text={settings.invoice_guide} />
                </Typography>
              </Box>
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
              disabled={saving}
              onClick={() =>
                save(
                  { invoice_guide: settings.invoice_guide || "" },
                  "راهنمای پیگیری فاکتورها ذخیره شد.",
                )
              }
            >
              ذخیره راهنما
            </Button>
          </Card>
        </>
      )}
    </Stack>
  );
}

// صفحه‌ی اصلی: انتخاب تب؛ تب تنظیمات فقط برای دارنده‌ی insurance.manage نمایش داده می‌شود
export default function InsuranceAdminPage() {
  const { user } = useAuth();
  const canManage = Boolean(user?.can_manage_insurance);
  const [params] = useSearchParams();
  const [tab, setTab] = useState(
    params.get("tab") === "changes" ? "changes" : "list",
  );
  const [periods, setPeriods] = useState(null);
  const [selected, select] = useState(Number(params.get("period")));
  const [error, setError] = useState("");
  function load(id) {
    apiClient
      .get("/insurance/contracts")
      .then(({ data }) => {
        setPeriods(data);
        if (id) select(id);
      })
      .catch(() => setError("دریافت دوره‌های بیمه ناموفق بود."));
  }
  useEffect(() => {
    load();
  }, []);
  const period =
    periods?.find((c) => c.id === selected) ||
    periods?.find((c) => c.current) ||
    periods?.[0];
  const tabs = [
    { key: "list", label: "ثبت‌نام‌ها" },
    {
      key: "changes",
      label:
        "درخواست تغییرات" +
        (period?.pending
          ? " (" + period.pending.toLocaleString("fa-IR") + ")"
          : ""),
    },
  ];
  if (canManage)
    tabs.push(
      { key: "grants", label: "ثبت‌نام اختصاصی" },
      { key: "settings", label: "قراردادها" },
    );
  return (
    <Box sx={{ maxWidth: 1200, mx: "auto" }}>
      <BackLink to="/" label="بازگشت" />
      <Typography variant="h5" fontWeight={700}>
        بیمه تکمیلی
      </Typography>
      {error ? (
        <Alert severity="error">{error}</Alert>
      ) : !periods ? (
        <CircularProgress />
      ) : !period ? (
        canManage ? (
          <PolicyEditor period={null} Settings={SettingsTab} onSaved={load} />
        ) : (
          <Alert severity="info">هنوز قراردادی برای بیمه تکمیلی تعریف نشده است.</Alert>
        )
      ) : (
        <>
          <PeriodSelect choices={periods} value={period.id} onChange={select} />
          <PillTabs
            value={tab}
            onChange={setTab}
            tabs={tabs}
            sx={{
              mb: 2,
              borderRadius: 3,
              gridTemplateColumns: {
                xs: "repeat(2,1fr)",
                sm: "repeat(" + tabs.length + ",1fr)",
              },
            }}
          />
          <Box key={period.id}>
            {tab === "list" ? (
              <RegistrationsTab
                canManage={canManage && !period.archived}
                period={period}
              />
            ) : tab === "changes" ? (
              <Changes
                period={period}
                canManage={canManage}
                Detail={RegistrationDialog}
                onDecision={() => load()}
              />
            ) : tab === "grants" ? (
              period.archived ? (
                <Alert severity="info">
                  مهلت جدید برای دوره آرشیوی قابل ایجاد نیست.
                </Alert>
              ) : (
                <GrantsTab period={period} />
              )
            ) : (
              <PolicyEditor
                period={period}
                hasLegacy={periods.some((c) => c.id === 1 && !c.private_only)}
                Settings={SettingsTab}
                onSaved={load}
              />
            )}
          </Box>
        </>
      )}
    </Box>
  );
}
