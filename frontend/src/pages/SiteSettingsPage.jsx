// صفحه‌ی تنظیمات یک سایت (مسیر /sites/:siteId/settings).
// تب‌ها: اتصال دیتابیس منبع، Mapping ستون‌های پرسنل، موقعیت GPS، نگاشت تردد کاراوب و نگاشت مرخصی/ماموریت کاراوب.
// هر تب فرم مستقل خود را با ذخیره/حذف جداگانه دارد و نام جداول/ستون‌های کاراوب از همین‌جا قابل‌تغییر است.
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { useNavigate, useParams, useSearchParams } from "react-router-dom";
import {
  Accordion,
  AccordionDetails,
  AccordionSummary,
  Alert,
  Box,
  Button,
  Card,
  Checkbox,
  Chip,
  CircularProgress,
  Divider,
  FormControlLabel,
  MenuItem,
  Stack,
  TextField,
  Typography,
} from "@mui/material";
import DeleteOutlineIcon from "@mui/icons-material/DeleteOutline";
import SaveOutlinedIcon from "@mui/icons-material/SaveOutlined";
import ExpandMoreIcon from "@mui/icons-material/ExpandMore";
import {
  deleteSiteAttendanceMapping,
  deleteSiteConnection,
  deleteSiteMapping,
  fetchSiteAttendanceMapping,
  fetchSiteConnection,
  fetchSiteMapping,
  fetchSiteGps,
  updateSiteGpsLocation,
  upsertSiteAttendanceMapping,
  upsertSiteConnection,
  upsertSiteMapping,
} from "../api/sites";
import {
  deleteLeaveRequestMapping,
  fetchKaraSchemaDefaults,
  fetchLeaveRequestMapping,
  saveLeaveRequestMapping,
} from "../api/leaveRequestsAdmin";
import OrgRootFilterSection from "../components/OrgRootFilterSection";
import SchemaDiscoveryDialog from "../components/SchemaDiscoveryDialog";
import BackLink from "../components/BackLink";
import { useReadScope } from "../context/AuthContext";
import { cacheGeneration } from "../api/swrCache";
import PillTabs from "../components/PillTabs";

// انواع دیتابیس منبع قابل اتصال
const DB_TYPES = [
  { value: "postgresql", label: "PostgreSQL" },
  { value: "mysql", label: "MySQL" },
  { value: "mssql", label: "SQL Server" },
];

// مقادیر اولیه‌ی فرم‌های اتصال، Mapping پرسنل و نگاشت تردد (وقتی هنوز چیزی ذخیره نشده)
const EMPTY_CONNECTION = {
  db_type: "postgresql",
  host: "",
  port: 5432,
  database_name: "",
  username: "",
  password: "",
};
const EMPTY_MAPPING = {
  table_name: "",
  personnel_code_column: "",
  national_code_column: "",
  first_name_column: "",
  last_name_column: "",
  mobile_column: "",
  email_column: "",
  address_column: "",
  birth_date_column: "",
  hire_date_column: "",
  gender_column: "",
  is_active_column: "",
  is_active_inverted: false,
  branch_code_column: "",
  branch_code_value: "",
  department_column: "",
  department_lookup_table: "",
  department_lookup_id_column: "",
  department_lookup_name_column: "",
  department_lookup_parent_column: "",
  root_department_codes: [],
  position_column: "",
  position_lookup_table: "",
  position_lookup_id_column: "",
  position_lookup_name_column: "",
  photo_table: "",
  photo_emp_no_column: "",
  photo_thumbnail_column: "",
  photo_small_column: "",
  termination_date_column: "",
  termination_reason_column: "",
  education_column: "",
  education_lookup_table: "",
  education_lookup_id_column: "",
  education_lookup_name_column: "",
  turnover_start_month: "",
  history_table: "",
  history_order_column: "",
};
const EMPTY_ATTENDANCE_MAPPING = {
  table_name: "",
  personnel_code_column: "",
  mapping_mode: "single_column",
  date_column: "",
  time_column: "",
  enter_date_column: "",
  enter_time_column: "",
  exit_date_column: "",
  exit_time_column: "",
  calendar_table_name: "",
  calendar_year_column: "",
  calendar_month_column: "",
  calendar_day_column_prefix: "",
  calendar_branch_column: "",
  kara_schema: {},
};
// نام‌های پیش‌فرض کاراوب برای فیلدهای اصلی تب «نگاشت تردد»؛ دکمه‌ی «پر کردن با نام‌های کاراوب»
// فیلدهای خالی را با این‌ها پر می‌کند (تا ذخیره نشود اثری ندارد)
const KARA_ATTENDANCE_MAIN_DEFAULTS = {
  table_name: "DataFile",
  personnel_code_column: "Emp_No",
  mapping_mode: "single_column",
  date_column: "Date",
  time_column: "Time",
  calendar_table_name: "Calen",
  calendar_year_column: "Year",
  calendar_month_column: "Month",
  calendar_day_column_prefix: "D",
  calendar_branch_column: "BranchCode",
};

// مقدار اولیه‌ی فرم نگاشت مرخصی/ماموریت با نام‌های پیش‌فرض جداول و ستون‌های کاراوب
const EMPTY_LEAVE_MAPPING = {
  table_name: "WF_Requests",
  request_id_column: "RequestId",
  emp_no_column: "Emp_No",
  submitting_date_column: "SubmittingDate",
  card_no_column: "Card_No",
  start_date_column: "StartDate",
  end_date_column: "EndDate",
  start_hour_column: "StartHour",
  end_hour_column: "EndHour",
  duration_column: "Duration",
  is_final_approved_column: "IsFinalApproved",
  approval_by_manager_column: "ApprovalByManagerEmp_No",
  approval_date_column: "ApprovalDate",
  operations_id_column: "OperationsID",
  description_column: "Description",
  cur_emp_no_column: "CurEmp_NO",
  manager_idea_column: "ManagerIdea",
  is_first_time_shift_column: "IsFirstTimeShift",
  persian_start_date_column: "PersianStartDate",
  application_id_column: "ApplicationId",
  source_column: "Source",
  destination_column: "Distination", // املای نام ستون در کاراوب همین است
  branch_code_column: "BranchCode",
  branch_code_value: null,
  application_id_value: 4, // مقدار ApplicationId درخواست‌های ثبت‌شده از پرتال
  kara_schema: {},
  action_id_column: "ActionId",
  action_lookup_table_name: "WF_Action",
  action_lookup_id_column: "ActionId",
  action_lookup_desc_column: "Fdesc",
  operation_lookup_table_name: "WF_OperationTypes",
  operation_lookup_id_column: "OperationId",
  operation_lookup_desc_column: "Name",
  card_lookup_table_name: "WF_Cards",
  card_lookup_id_column: "Card_No",
  card_lookup_desc_column: "Title",
  employee_table_name: "Employee",
  employee_emp_no_column: "Emp_No",
  employee_sec_no_column: "Sec_No",
  section_table_name: "Sections",
  section_sec_no_column: "Sec_No",
  section_manager_emp_no_column: "ManagerEmp_No",
  section_parent_column: "TFather",
  wf_reviews_table_name: "WF_Reviews",
  wf_attachment_table_name: "WF_Attachment",
  wf_moveup_table_name: "WF_MoveUp",
  wf_parallel_approval_table_name: "WF_RequestParallelApproval",
  wf_reviews_request_id_column: "RequestId",
  wf_reviews_reviewed_emp_no_column: "ReviewedEmp_No",
  wf_reviews_description_column: "Description",
  wf_reviews_type_column: "ReviewType",
  wf_reviews_date_column: "ReviewDate",
  wf_reviews_show_to_personal_column: "ShowToPersonal",
  wf_reviews_approved_type_value: 4, // مقدار ReviewType برای نظر «تأیید»
};

// عنوان فارسی گروه‌های کلیدهای kara_schema (پیشوند قبل از نقطه در کلید، مثل datafile.table).
// هر نام جدول/ستون مورد استفاده در ثبت کارکرد و گزارش مرخصی/ماموریت کاراوب از این گروه‌ها قابل‌تغییر است؛
// پیش‌فرض همان نام واقعی کاراوب است.
const KARA_SCHEMA_GROUPS = {
  // تب «نگاشت تردد»
  datafile:
    "ستون‌های تکمیلی جدول تردد (اعمال مرخصی/ماموریت ساعتی؛ Modify/Direction/VT/AC/DeviceNumber برای درج تردد فراموش‌شده)",
  log_datafile: "لاگ تغییر ترددها (اختیاری)",
  daily_work:
    "کارکرد روزانه - شماره شیفت هر روز (برای تعطیل شیفتی و کسر مرخصی)",
  shifts: "شیفت‌ها - ساعت کسر مرخصی استحقاقی",
  grp_shift: "تقویم شیفت گروهی (برای کسر مرخصی ماه‌های آینده)",
  emp_grps: "گروه شیفت پرسنل",
  // تب «مرخصی/ماموریت»
  wf_requests: "ستون‌های تکمیلی جدول درخواست",
  wf_reviews: "ستون شناسه جدول نظر تأییدکننده",
  wf_attachment: "ستون شناسه درخواست در جدول پیوست‌ها",
  wf_moveup:
    "جدول صعود/ارجاع (ارجاع تردد فراموش‌شده از سرپرست به مسئول نیروی انسانی)",
  wf_parallel: "ستون شناسه درخواست در جدول تأیید موازی",
  wf_request_state: "جدول وضعیت/ابطال درخواست",
  users: "کاربران کاراوب (ثبت‌کننده تغییر - برای ثبت در کارکرد الزامی)",
  wf_substitute:
    "جانشین مدیران (جانشین فعال، درخواست‌های مدیر را در کارتابل پرتال می‌بیند و تأیید می‌کند)",
  mor_mam: "مرخصی/ماموریت روزانه",
  log_mor_mam: "لاگ مرخصی/ماموریت روزانه (اختیاری)",
  cards: "ستون‌های تکمیلی جدول کارت‌ها",
};

// فیلدهای ستون‌های تکمیلی کاراوب (kara_schema) گروه‌بندی‌شده بر اساس پیشوند کلید.
// ورودی: مقادیر فعلی، نام‌های پیش‌فرض، onChange(مقادیر جدید) و disabled.
// هر گروه فقط وقتی فعال است که نگاشت شده باشد: گروه جدول‌دار با نام جدول خالی غیرفعال است و
// با نام جدول پر همه‌ی ستون‌هایش لازم است. دکمه‌ی «پر کردن» فقط فرم را پر می‌کند و تا ذخیره اعمال نمی‌شود.
function KaraSchemaFields({ values, defaults, onChange, disabled }) {
  const keys = Object.keys(defaults || {});
  if (keys.length === 0) return null;
  // گروه‌بندی کلیدها بر اساس پیشوند قبل از نقطه با حفظ ترتیب
  const groups = [];
  for (const key of keys) {
    const group = key.split(".")[0];
    let entry = groups.find((g) => g.group === group);
    if (!entry) {
      entry = { group, keys: [] };
      groups.push(entry);
    }
    entry.keys.push(key);
  }
  const current = values || {};

  // فیلدهای خالی را با نام‌های پیش‌فرض کاراوب پر می‌کند
  function fillWithDefaults() {
    const next = { ...current };
    for (const key of keys) if (!next[key]) next[key] = defaults[key];
    onChange(next);
  }

  // همه‌ی کلیدهای یک گروه را پاک می‌کند (گروه نگاشت‌نشده می‌شود)
  function clearGroup(groupKeys) {
    const next = { ...current };
    for (const key of groupKeys) delete next[key];
    onChange(next);
  }

  return (
    <Stack spacing={2}>
      <Box>
        <Button
          size="small"
          variant="outlined"
          onClick={fillWithDefaults}
          disabled={disabled}
        >
          پر کردن فیلدهای خالی با نام‌های کاراوب
        </Button>
      </Box>
      {groups.map(({ group, keys: groupKeys }) => {
        const tableKey = `${group}.table`;
        const hasTable = groupKeys.includes(tableKey);
        const mapped = hasTable
          ? Boolean(current[tableKey])
          : groupKeys.some((k) => current[k]); // جدول‌دار: نام جدول پر؛ بدون جدول: حداقل یک ستون پر
        return (
          <Box key={group}>
            <Stack
              direction="row"
              spacing={1}
              alignItems="center"
              sx={{ mb: 1 }}
            >
              <Typography variant="body2" fontWeight={700}>
                {KARA_SCHEMA_GROUPS[group] || group}
              </Typography>
              <Chip
                size="small"
                color={mapped ? "success" : "default"}
                label={mapped ? "نگاشت شده" : "نگاشت نشده"}
              />
              {mapped && (
                <Button
                  size="small"
                  color="error"
                  onClick={() => clearGroup(groupKeys)}
                  disabled={disabled}
                >
                  پاک کردن
                </Button>
              )}
            </Stack>
            <Stack direction="row" flexWrap="wrap" useFlexGap spacing={1.5}>
              {groupKeys.map((key) => {
                const role = key.split(".")[1];
                // برچسب فیلد بر اساس نقش کلید یا نام پیش‌فرض کاراوب؛ برای کلیدهای اختیاری بدون پیش‌فرض
                // (مثل cards.branch_code) از نام نقش استفاده می‌شود
                const label =
                  role === "table"
                    ? "نام جدول"
                    : role === "day_prefix"
                      ? "پیشوند ستون روزها"
                      : role === "card_prefix"
                        ? "پیشوند ستون ترددها (۱ تا ۲۴)"
                        : key === "cards.branch_code"
                          ? "ستون شعبه (فقط WF_Cards: BranchCode)"
                          : defaults[key]
                            ? `ستون ${defaults[key]}`
                            : `ستون ${role} (اختیاری)`;
                return (
                  <TextField
                    key={key}
                    size="small"
                    label={label}
                    value={current[key] || ""}
                    placeholder={defaults[key]}
                    onChange={(e) =>
                      onChange({ ...current, [key]: e.target.value })
                    }
                    disabled={disabled}
                    sx={{ minWidth: 190 }}
                    inputProps={{ dir: "ltr" }}
                  />
                );
              })}
            </Stack>
          </Box>
        );
      })}
    </Stack>
  );
}

// آکاردئون جمع‌شونده‌ی ستون‌های تکمیلی کاراوب با عنوان و توضیح؛ بقیه‌ی ورودی‌ها به KaraSchemaFields داده می‌شوند
function KaraSchemaAccordion({
  title,
  description,
  values,
  defaults,
  onChange,
  disabled,
}) {
  return (
    <Accordion
      variant="outlined"
      disableGutters
      sx={{ borderRadius: 2, "&:before": { display: "none" } }}
    >
      <AccordionSummary expandIcon={<ExpandMoreIcon />}>
        <Typography variant="subtitle2" fontWeight={700}>
          {title}
        </Typography>
      </AccordionSummary>
      <AccordionDetails>
        <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
          {description}
        </Typography>
        <KaraSchemaFields
          values={values}
          defaults={defaults}
          onChange={onChange}
          disabled={disabled}
        />
      </AccordionDetails>
    </Accordion>
  );
}

// کامپوننت صفحه‌ی تنظیمات سایت؛ siteId از URL و تب اولیه از پارامتر ?tab= خوانده می‌شود.
// همه‌ی تنظیمات سایت را یک‌جا بارگذاری و فرم هر تب را مدیریت می‌کند.
const sectionReads = {
  gps: fetchSiteGps, connection: fetchSiteConnection, mapping: fetchSiteMapping,
  "attendance-mapping": fetchSiteAttendanceMapping, "leave-mapping": fetchLeaveRequestMapping,
};

function readError(err) {
  switch (err.response?.status) {
    case 403: return "اجازهٔ دسترسی به این بخش از تنظیمات سایت را ندارید.";
    case 404: return "سایت یا مسیر تنظیمات پیدا نشد. فهرست سایت‌ها را بررسی کنید.";
    case 409: return "مدیر دیگری تنظیمات را تغییر داده یا نسخهٔ فرم معتبر نیست. با دریافت مجدد، ویرایش ذخیره‌نشدهٔ همین بخش جایگزین می‌شود.";
    default: return err.invalidSnapshot
      ? "نسخهٔ معتبر تنظیمات دریافت نشد. هماهنگی نسخهٔ پرتال و سرور را بررسی کنید."
      : "دریافت اطلاعات این بخش ناموفق بود. تنظیمات ذخیره‌شده را نمی‌توان تأیید کرد.";
  }
}

export default function SiteSettingsPage() {
  const { siteId } = useParams();
  const scope = useReadScope();
  return <SettingsForm key={`${scope}:${siteId}`} siteId={siteId} scope={scope} />;
}

function SettingsForm({ siteId, scope }) {
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();
  // تب اولیه از پارامتر ?tab=؛ مقدار نامعتبر یا خالی = connection
  const initialTab = [
    "mapping",
    "gps",
    "attendance-mapping",
    "leave-mapping",
  ].includes(searchParams.get("tab"))
    ? searchParams.get("tab")
    : "connection";

  const [site, setSite] = useState(null); // اطلاعات سایت؛ null = یافت نشد/در حال بارگذاری
  const [attendanceMappingForm, setAttendanceMappingForm] = useState(
    EMPTY_ATTENDANCE_MAPPING,
  );
  const [hasExistingAttendanceMapping, setHasExistingAttendanceMapping] =
    useState(false); // آیا نگاشت تردد روی سرور ذخیره شده است (برای نمایش دکمه‌ی حذف)
  const [isSavingAttendanceMapping, setIsSavingAttendanceMapping] =
    useState(false);
  const [attendanceMappingResult, setAttendanceMappingResult] = useState(null); // { success, message } | null
  const [leaveMappingForm, setLeaveMappingForm] = useState(EMPTY_LEAVE_MAPPING);
  // نام‌های پیش‌فرض ستون‌های تکمیلی کاراوب ({ attendance, leave }) برای دکمه‌های «پر کردن»
  const [karaDefaults, setKaraDefaults] = useState(null);

  // همه‌ی فیلدهای خالی فرم (فیلدهای اصلی و ستون‌های تکمیلی kara_schema) را با نام‌های کاراوب پر می‌کند.
  // ورودی: فرم، پیش‌فرض‌های اصلی و پیش‌فرض‌های kara_schema؛ خروجی: فرم جدید
  function fillEmpty(form, mainDefaults, schemaDefaults) {
    const next = { ...form };
    for (const [key, value] of Object.entries(mainDefaults)) {
      if (next[key] === "" || next[key] === null || next[key] === undefined)
        next[key] = value;
    }
    const schema = { ...(next.kara_schema || {}) };
    for (const [key, value] of Object.entries(schemaDefaults || {}))
      if (!schema[key] && value) schema[key] = value;
    next.kara_schema = schema;
    return next;
  }
  // پر کردن فیلدهای خالی فرم نگاشت تردد با نام‌های کاراوب
  function fillAttendanceWithKara() {
    setAttendanceMappingForm(
      fillEmpty(
        attendanceMappingForm,
        KARA_ATTENDANCE_MAIN_DEFAULTS,
        karaDefaults?.attendance,
      ),
    );
  }
  // پر کردن فیلدهای خالی فرم مرخصی با نام‌های کاراوب (kara_schema و مقدار شعبه جزو پیش‌فرض‌های اصلی نیستند)
  function fillLeaveWithKara() {
    const {
      kara_schema: _ignored,
      branch_code_value: _bv,
      ...mainDefaults
    } = EMPTY_LEAVE_MAPPING;
    setLeaveMappingForm(
      fillEmpty(leaveMappingForm, mainDefaults, karaDefaults?.leave),
    );
  }
  // بارگذاری نام‌های پیش‌فرض ستون‌های تکمیلی کاراوب از سرور
  const [defaultsError, setDefaultsError] = useState(false);
  const [defaultsAttempt, setDefaultsAttempt] = useState(0);
  useEffect(() => {
    let active = true;
    setDefaultsError(false);
    fetchKaraSchemaDefaults().then(data => {
      if (!data?.attendance || !data?.leave) throw new Error("Missing KaraWeb defaults");
      if (active) setKaraDefaults(data);
    }).catch(() => { if (active) setDefaultsError(true); });
    return () => { active = false; };
  }, [defaultsAttempt]);
  const [hasExistingLeaveMapping, setHasExistingLeaveMapping] = useState(false);
  const [isSavingLeaveMapping, setIsSavingLeaveMapping] = useState(false);
  const [leaveMappingResult, setLeaveMappingResult] = useState(null); // { success, message } | null
  const [tab, setTab] = useState(initialTab);
  const [sections, setSections] = useState({});
  const current = useRef({});
  const mounted = useRef(false);

  const [connectionForm, setConnectionForm] = useState(EMPTY_CONNECTION);
  const [hasExistingConnection, setHasExistingConnection] = useState(false);
  const [schemaDiscoveryOpen, setSchemaDiscoveryOpen] = useState(false); // دیالوگ کشف خودکار جداول/ستون‌های دیتابیس منبع
  const [mappingForm, setMappingForm] = useState(EMPTY_MAPPING);
  const [hasExistingMapping, setHasExistingMapping] = useState(false);
  const [gpsForm, setGpsForm] = useState({
    gps_latitude: "",
    gps_longitude: "",
    gps_radius_meters: "",
  });
  const [isSavingGps, setIsSavingGps] = useState(false);
  const [gpsResult, setGpsResult] = useState(null); // { success, message } | null

  const [error, setError] = useState("");
  const [result, setResult] = useState(null); // نتیجه‌ی ذخیره/حذف تب‌های اتصال و Mapping: { success, message } | null
  const [isSaving, setIsSaving] = useState(false);

  // Apply a verified response only to its own form. Preserve the existing
  // KaraWeb defaults, schema overrides and hidden fields on every read.
  function applySnapshot(section, data) {
    switch (section) {
      case "gps": {
        const siteData = data;
        setSite(siteData);
        setGpsForm({
          gps_latitude: siteData.gps_latitude ?? "",
          gps_longitude: siteData.gps_longitude ?? "",
          gps_radius_meters: siteData.gps_radius_meters ?? "",
        });
        break;
      }
      case "connection": {
        const connection = data;
        if (!data) {
          setConnectionForm(EMPTY_CONNECTION);
          setHasExistingConnection(false);
          break;
        }
        setConnectionForm({
          db_type: connection.db_type,
          host: connection.host,
          port: connection.port,
          database_name: connection.database_name,
          username: connection.username,
          password: "", // پسورد هرگز از سرور برنمی‌گردد؛ خالی یعنی بدون تغییر
        });
        setHasExistingConnection(true);
        break;
      }
      case "mapping": {
        const mapping = data;
        if (!data) {
          setMappingForm(EMPTY_MAPPING);
          setHasExistingMapping(false);
          break;
        }
        setMappingForm({
          table_name: mapping.table_name,
          personnel_code_column: mapping.personnel_code_column,
          national_code_column: mapping.national_code_column || "",
          first_name_column: mapping.first_name_column,
          last_name_column: mapping.last_name_column,
          mobile_column: mapping.mobile_column || "",
          email_column: mapping.email_column || "",
          address_column: mapping.address_column || "",
          birth_date_column: mapping.birth_date_column || "",
          hire_date_column: mapping.hire_date_column || "",
          gender_column: mapping.gender_column || "",
          is_active_column: mapping.is_active_column || "",
          is_active_inverted: mapping.is_active_inverted || false,
          branch_code_column: mapping.branch_code_column || "",
          branch_code_value: mapping.branch_code_value || "",
          department_column: mapping.department_column || "",
          department_lookup_table: mapping.department_lookup_table || "",
          department_lookup_id_column:
            mapping.department_lookup_id_column || "",
          department_lookup_name_column:
            mapping.department_lookup_name_column || "",
          department_lookup_parent_column:
            mapping.department_lookup_parent_column || "",
          root_department_codes: mapping.root_department_codes || [],
          position_column: mapping.position_column || "",
          position_lookup_table: mapping.position_lookup_table || "",
          position_lookup_id_column: mapping.position_lookup_id_column || "",
          position_lookup_name_column:
            mapping.position_lookup_name_column || "",
          photo_table: mapping.photo_table || "",
          photo_emp_no_column: mapping.photo_emp_no_column || "",
          photo_thumbnail_column: mapping.photo_thumbnail_column || "",
          photo_small_column: mapping.photo_small_column || "",
          termination_date_column: mapping.termination_date_column || "",
          termination_reason_column: mapping.termination_reason_column || "",
          education_column: mapping.education_column || "",
          education_lookup_table: mapping.education_lookup_table || "",
          education_lookup_id_column:
            mapping.education_lookup_id_column || "",
          education_lookup_name_column:
            mapping.education_lookup_name_column || "",
          turnover_start_month: mapping.turnover_start_month || "",
          history_table: mapping.history_table || "",
          history_order_column: mapping.history_order_column || "",
        });
        setHasExistingMapping(true);
        break;
      }
      case "attendance-mapping": {
        const attendanceMapping = data;
        if (!data) {
          setAttendanceMappingForm(EMPTY_ATTENDANCE_MAPPING);
          setHasExistingAttendanceMapping(false);
          break;
        }
        setAttendanceMappingForm({
          table_name: attendanceMapping.table_name,
          personnel_code_column: attendanceMapping.personnel_code_column,
          mapping_mode: attendanceMapping.mapping_mode || "single_column",
          date_column: attendanceMapping.date_column || "",
          time_column: attendanceMapping.time_column || "",
          enter_date_column: attendanceMapping.enter_date_column || "",
          enter_time_column: attendanceMapping.enter_time_column || "",
          exit_date_column: attendanceMapping.exit_date_column || "",
          exit_time_column: attendanceMapping.exit_time_column || "",
          calendar_table_name: attendanceMapping.calendar_table_name || "",
          calendar_year_column: attendanceMapping.calendar_year_column || "",
          calendar_month_column:
            attendanceMapping.calendar_month_column || "",
          calendar_day_column_prefix:
            attendanceMapping.calendar_day_column_prefix || "",
          calendar_branch_column:
            attendanceMapping.calendar_branch_column || "",
          kara_schema: attendanceMapping.kara_schema || {},
        });
        setHasExistingAttendanceMapping(true);
        break;
      }
      case "leave-mapping": {
        const leaveMapping = data;
        if (!data) {
          setLeaveMappingForm(EMPTY_LEAVE_MAPPING);
          setHasExistingLeaveMapping(false);
          break;
        }
        setLeaveMappingForm({ ...EMPTY_LEAVE_MAPPING, ...leaveMapping });
        setHasExistingLeaveMapping(true);
        break;
      }
    }
  }

  function publish(section, state) {
    current.current[section] = state;
    setSections(prev => ({ ...prev, [section]: state }));
  }

  const live = () => mounted.current && cacheGeneration() === scope;
  async function load(section) {
    if (!live()) return;
    current.current[section]?.controller?.abort();
    const controller = new AbortController();
    const pending = { controller };
    publish(section, pending);
    const valid = () => live() && current.current[section] === pending;
    try {
      const { data, revision } = await sectionReads[section](siteId, { signal: controller.signal });
      if (!valid()) return;
      applySnapshot(section, data);
      publish(section, { revision });
    } catch (err) {
      if (valid()) publish(section, { error: readError(err) });
    }
  }

  useLayoutEffect(() => {
    mounted.current = true;
    for (const section of Object.keys(sectionReads)) void load(section);
    return () => {
      mounted.current = false;
      for (const state of Object.values(current.current)) state.controller?.abort();
    };
    // A changed site or login mounts a new keyed form.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  async function save(section, action, payload) {
    const state = current.current[section];
    if (!live() || tab !== section || !state?.revision || state !== sections[section] || state.busy)
      throw new Error("Stale settings form");
    state.busy = true;
    try {
      const args = payload === undefined ? [] : [payload];
      const { data, revision } = await action(siteId, ...args, { revision: state.revision });
      if (!live() || state !== current.current[section]) throw new Error("Stale settings response");
      applySnapshot(section, data);
      publish(section, { revision });
      return data;
    } catch (err) {
      if (live() && (err.invalidSnapshot || [403, 404, 409].includes(err.response?.status)))
        publish(section, { error: readError(err) });
      throw err;
    } finally {
      state.busy = false;
    }
  }

  function handleTabChange(_, value) {
    setTab(value);
    setResult(null);
    setError("");
    setSearchParams({ tab: value });
  }

  // اطلاعات اتصال دیتابیس منبع را ذخیره می‌کند (رمز خالی = بدون تغییر رمز فعلی)
  async function handleSaveConnection() {
    setError("");
    setResult(null);
    setIsSaving(true);
    try {
      await save("connection", upsertSiteConnection, connectionForm);
      setHasExistingConnection(true);
      setResult({ success: true, message: "اطلاعات اتصال دیتابیس ذخیره شد." });
    } catch (err) {
      setResult({
        success: false,
        message: err.response?.data?.detail || "ذخیره اتصال با خطا مواجه شد.",
      });
    } finally {
      setIsSaving(false);
    }
  }

  // پس از تأیید، اتصال دیتابیس سایت را حذف و فرم را خالی می‌کند
  async function handleDeleteConnection() {
    if (!window.confirm("اتصال دیتابیس این سایت حذف شود؟")) return;
    setIsSaving(true);
    try {
      await save("connection", deleteSiteConnection);
      setConnectionForm(EMPTY_CONNECTION);
      setHasExistingConnection(false);
      setResult({ success: true, message: "اتصال دیتابیس حذف شد." });
    } catch (err) {
      setResult({
        success: false,
        message: err.response?.data?.detail || "حذف اتصال با خطا مواجه شد.",
      });
    } finally {
      setIsSaving(false);
    }
  }

  // Mapping ستون‌های پرسنل را ذخیره می‌کند
  async function handleSaveMapping() {
    setError("");
    setResult(null);
    setIsSaving(true);
    try {
      await save("mapping", upsertSiteMapping, mappingForm);
      setHasExistingMapping(true);
      setResult({ success: true, message: "Mapping ستون‌ها ذخیره شد." });
    } catch (err) {
      // خطای اعتبارسنجی 422 آرایه‌ای از اشیاء است، نه متن
      const detail = err.response?.data?.detail;
      const message = Array.isArray(detail)
        ? detail
            .map((d) => String(d.msg || "").replace(/^Value error, /, ""))
            .join("، ")
        : detail;
      setResult({
        success: false,
        message: message || "ذخیره Mapping با خطا مواجه شد.",
      });
    } finally {
      setIsSaving(false);
    }
  }

  // پس از تأیید، Mapping ستون‌های پرسنل را حذف و فرم را خالی می‌کند
  async function handleDeleteMapping() {
    if (!window.confirm("Mapping ستون‌های این سایت حذف شود؟")) return;
    setIsSaving(true);
    try {
      await save("mapping", deleteSiteMapping);
      setMappingForm(EMPTY_MAPPING);
      setHasExistingMapping(false);
      setResult({ success: true, message: "Mapping ستون‌ها حذف شد." });
    } catch (err) {
      setResult({
        success: false,
        message: err.response?.data?.detail || "حذف Mapping با خطا مواجه شد.",
      });
    } finally {
      setIsSaving(false);
    }
  }

  // موقعیت فعلی دستگاه (Geolocation با دقت بالا) را در فیلدهای عرض و طول جغرافیایی می‌گذارد
  function handleUseCurrentLocation() {
    if (!("geolocation" in navigator)) {
      setGpsResult({
        success: false,
        message: "مرورگر شما از موقعیت‌یابی پشتیبانی نمی‌کند.",
      });
      return;
    }
    navigator.geolocation.getCurrentPosition(
      (position) => {
        setGpsForm((prev) => ({
          ...prev,
          gps_latitude: position.coords.latitude,
          gps_longitude: position.coords.longitude,
        }));
      },
      () => {
        setGpsResult({
          success: false,
          message:
            "دریافت موقعیت فعلی با خطا مواجه شد — دسترسی مکان را بررسی کنید.",
        });
      },
      { enableHighAccuracy: true, timeout: 15000 },
    );
  }

  // موقعیت GPS و شعاع مجاز سایت را ذخیره می‌کند؛ هر سه فیلد باید پر یا هر سه خالی باشند
  // (خالی = غیرفعال‌شدن محدودیت مکانی)
  async function handleSaveGps() {
    setGpsResult(null);
    setIsSavingGps(true);
    try {
      const hasAny =
        gpsForm.gps_latitude !== "" ||
        gpsForm.gps_longitude !== "" ||
        gpsForm.gps_radius_meters !== "";
      const hasAll =
        gpsForm.gps_latitude !== "" &&
        gpsForm.gps_longitude !== "" &&
        gpsForm.gps_radius_meters !== "";
      if (hasAny && !hasAll) {
        setGpsResult({
          success: false,
          message:
            "برای تنظیم موقعیت، هر سه فیلد را پر کنید (یا برای پاک‌کردن، هر سه را خالی بگذارید).",
        });
        return;
      }
      await save("gps", updateSiteGpsLocation, {
        gps_latitude: hasAll ? Number(gpsForm.gps_latitude) : null,
        gps_longitude: hasAll ? Number(gpsForm.gps_longitude) : null,
        gps_radius_meters: hasAll ? Number(gpsForm.gps_radius_meters) : null,
      });
      setGpsResult({
        success: true,
        message: hasAll
          ? "موقعیت GPS ذخیره شد."
          : "محدودیت مکانی این سایت غیرفعال شد.",
      });
    } catch (err) {
      setGpsResult({
        success: false,
        message: err.response?.data?.detail || "ذخیره با خطا مواجه شد.",
      });
    } finally {
      setIsSavingGps(false);
    }
  }

  // نگاشت تردد (به‌همراه kara_schema) را ذخیره می‌کند
  async function handleSaveAttendanceMapping() {
    setAttendanceMappingResult(null);
    setIsSavingAttendanceMapping(true);
    try {
      await save("attendance-mapping", upsertSiteAttendanceMapping, attendanceMappingForm);
      setHasExistingAttendanceMapping(true);
      setAttendanceMappingResult({
        success: true,
        message: "نگاشت تردد ذخیره شد.",
      });
    } catch (err) {
      setAttendanceMappingResult({
        success: false,
        message:
          err.response?.data?.detail || "ذخیره نگاشت تردد با خطا مواجه شد.",
      });
    } finally {
      setIsSavingAttendanceMapping(false);
    }
  }

  // نگاشت مرخصی/ماموریت را ذخیره و فرم را با مقادیر برگشتی سرور (روی پیش‌فرض‌ها) به‌روز می‌کند
  async function handleSaveLeaveMapping() {
    setLeaveMappingResult(null);
    setIsSavingLeaveMapping(true);
    try {
      await save("leave-mapping", saveLeaveRequestMapping, leaveMappingForm);
      setHasExistingLeaveMapping(true);
      setLeaveMappingResult({
        success: true,
        message: "نگاشت مرخصی/ماموریت ذخیره شد.",
      });
    } catch (err) {
      setLeaveMappingResult({
        success: false,
        message:
          err.response?.data?.detail ||
          "ذخیره نگاشت مرخصی/ماموریت با خطا مواجه شد.",
      });
    } finally {
      setIsSavingLeaveMapping(false);
    }
  }

  // پس از تأیید، نگاشت مرخصی/ماموریت را حذف و فرم را به پیش‌فرض برمی‌گرداند
  async function handleDeleteLeaveMapping() {
    if (
      !window.confirm(
        "نگاشت مرخصی/ماموریت این سایت حذف شود؟ ثبت درخواست جدید برای پرسنل این سایت دیگر ممکن نخواهد بود.",
      )
    )
      return;
    setIsSavingLeaveMapping(true);
    try {
      await save("leave-mapping", deleteLeaveRequestMapping);
      setLeaveMappingForm(EMPTY_LEAVE_MAPPING);
      setHasExistingLeaveMapping(false);
      setLeaveMappingResult({
        success: true,
        message: "نگاشت مرخصی/ماموریت حذف شد.",
      });
    } catch (err) {
      setLeaveMappingResult({
        success: false,
        message:
          err.response?.data?.detail ||
          "حذف نگاشت مرخصی/ماموریت با خطا مواجه شد.",
      });
    } finally {
      setIsSavingLeaveMapping(false);
    }
  }

  /**
   * پیشنهاد ستون‌های تأییدشده در SchemaDiscoveryDialog را روی فرم مربوطه اعمال و به تب آن می‌رود.
   * ورودی: نوع نگاشت (employee، attendance_single، attendance_enter_exit، department_lookup،
   * position_lookup، photo، calendar)، نام جدول و پیشنهادها. فقط فرم پر می‌شود و ذخیره با دکمه‌ی «ذخیره» است.
   */
  function handleApplySuggestion(mappingType, tableName, suggestions) {
    const target = mappingType.startsWith("attendance") || mappingType === "calendar" ? "attendance-mapping" : "mapping";
    if (!live() || !current.current[target]?.revision) {
      setTab(target);
      return;
    }
    if (mappingType === "employee") {
      setMappingForm({
        ...mappingForm,
        table_name: tableName,
        personnel_code_column:
          suggestions.personnel_code?.column ||
          mappingForm.personnel_code_column,
        national_code_column:
          suggestions.national_code?.column || mappingForm.national_code_column,
        first_name_column:
          suggestions.first_name?.column || mappingForm.first_name_column,
        last_name_column:
          suggestions.last_name?.column || mappingForm.last_name_column,
        email_column: suggestions.email?.column || mappingForm.email_column,
        mobile_column: suggestions.mobile?.column || mappingForm.mobile_column,
        birth_date_column:
          suggestions.birth_date?.column || mappingForm.birth_date_column,
        is_active_column:
          suggestions.is_active?.column || mappingForm.is_active_column,
        department_column:
          suggestions.department?.column || mappingForm.department_column,
        position_column:
          suggestions.position?.column || mappingForm.position_column,
      });
      setTab("mapping");
    } else if (mappingType === "attendance_single") {
      setAttendanceMappingForm({
        ...attendanceMappingForm,
        table_name: tableName,
        mapping_mode: "single_column",
        personnel_code_column:
          suggestions.personnel_code?.column ||
          attendanceMappingForm.personnel_code_column,
        date_column: suggestions.date?.column || "",
        time_column: suggestions.time?.column || "",
        enter_date_column: "",
        enter_time_column: "",
        exit_date_column: "",
        exit_time_column: "",
      });
      setTab("attendance-mapping");
    } else if (mappingType === "attendance_enter_exit") {
      setAttendanceMappingForm({
        ...attendanceMappingForm,
        table_name: tableName,
        mapping_mode: "enter_exit_columns",
        personnel_code_column:
          suggestions.personnel_code?.column ||
          attendanceMappingForm.personnel_code_column,
        date_column: "",
        time_column: "",
        enter_date_column: suggestions.enter_date?.column || "",
        enter_time_column: suggestions.enter_time?.column || "",
        exit_date_column: suggestions.exit_date?.column || "",
        exit_time_column: suggestions.exit_time?.column || "",
      });
      setTab("attendance-mapping");
    } else if (mappingType === "department_lookup") {
      setMappingForm({
        ...mappingForm,
        department_lookup_table: tableName,
        department_lookup_id_column:
          suggestions.lookup_id?.column ||
          mappingForm.department_lookup_id_column,
        department_lookup_name_column:
          suggestions.lookup_name?.column ||
          mappingForm.department_lookup_name_column,
      });
      setTab("mapping");
    } else if (mappingType === "position_lookup") {
      setMappingForm({
        ...mappingForm,
        position_lookup_table: tableName,
        position_lookup_id_column:
          suggestions.lookup_id?.column ||
          mappingForm.position_lookup_id_column,
        position_lookup_name_column:
          suggestions.lookup_name?.column ||
          mappingForm.position_lookup_name_column,
      });
      setTab("mapping");
    } else if (mappingType === "photo") {
      setMappingForm({
        ...mappingForm,
        photo_table: tableName,
        photo_emp_no_column:
          suggestions.photo_emp_no?.column || mappingForm.photo_emp_no_column,
        photo_thumbnail_column:
          suggestions.photo_thumbnail?.column ||
          mappingForm.photo_thumbnail_column,
      });
      setTab("mapping");
    } else if (mappingType === "calendar") {
      setAttendanceMappingForm({
        ...attendanceMappingForm,
        calendar_table_name: tableName,
        calendar_year_column:
          suggestions.calendar_year?.column ||
          attendanceMappingForm.calendar_year_column,
        calendar_month_column:
          suggestions.calendar_month?.column ||
          attendanceMappingForm.calendar_month_column,
      });
      setTab("attendance-mapping");
    }
  }

  // پس از تأیید، نگاشت تردد را حذف و فرم را خالی می‌کند
  async function handleDeleteAttendanceMapping() {
    if (
      !window.confirm(
        "نگاشت تردد این سایت حذف شود؟ گزارش تردد ماهانه برای پرسنل این سایت دیگر در دسترس نخواهد بود.",
      )
    )
      return;
    setIsSavingAttendanceMapping(true);
    try {
      await save("attendance-mapping", deleteSiteAttendanceMapping);
      setAttendanceMappingForm(EMPTY_ATTENDANCE_MAPPING);
      setHasExistingAttendanceMapping(false);
      setAttendanceMappingResult({
        success: true,
        message: "نگاشت تردد حذف شد.",
      });
    } catch (err) {
      setAttendanceMappingResult({
        success: false,
        message:
          err.response?.data?.detail || "حذف نگاشت تردد با خطا مواجه شد.",
      });
    } finally {
      setIsSavingAttendanceMapping(false);
    }
  }

  const state = sections[tab];
  const ready = Boolean(state?.revision && sections.gps?.revision);
  const failed = sections.gps?.error ? "gps" : state?.error ? tab : null;
  const needsDefaults = tab === "attendance-mapping" || tab === "leave-mapping";
  const saving = isSaving || isSavingAttendanceMapping || isSavingGps || isSavingLeaveMapping;
  function retrySection() {
    if (failed === "gps") setGpsResult(null);
    else if (failed === "attendance-mapping") setAttendanceMappingResult(null);
    else if (failed === "leave-mapping") setLeaveMappingResult(null);
    else setResult(null);
    void load(failed);
  }

  return (
    <Box sx={{ maxWidth: 960, mx: "auto" }}>
      {/* سرصفحه مثل بقیه‌ی صفحه‌ها: دکمه‌ی بازگشت مشترک و عنوان راست‌چین؛ کارت پهن‌تر تا تب‌ها و فرم‌های بلند جا شوند */}
      <BackLink to="/sites" label="بازگشت" />
      <Typography variant="h5" fontWeight={700} sx={{ mb: 3 }}>
        تنظیمات سایت {site ? `— ${site.name}` : ""}
      </Typography>

      <Card variant="outlined" sx={{ p: 3, borderRadius: 3 }}>
        {/* نوار تب‌ها؛ handleTabChange امضای MUI (event, value) دارد و با null به‌جای event صدا زده می‌شود.
            در حین ذخیره، تغییر تب غیرفعال است. */}
        <PillTabs
          value={tab}
          onChange={(k) => !saving && handleTabChange(null, k)}
          tabs={[
            { key: "connection", label: "اتصال دیتابیس" },
            { key: "mapping", label: "Mapping ستون‌ها" },
            { key: "gps", label: "موقعیت GPS" },
            { key: "attendance-mapping", label: "نگاشت تردد" },
            { key: "leave-mapping", label: "نگاشت مرخصی/ماموریت" },
          ]}
        />

        {failed ? (
          <Alert severity="error" action={<Button color="inherit" onClick={retrySection}>تلاش دوباره</Button>}>
            {sections[failed].error}
          </Alert>
        ) : !ready ? (
          <Box sx={{ display: "flex", justifyContent: "center", py: 6 }}>
            <CircularProgress aria-label="دریافت تنظیمات سایت" />
          </Box>
        ) : null}
        {ready && needsDefaults && defaultsError && (
          <Alert severity="warning" action={<Button color="inherit" onClick={() => setDefaultsAttempt(n => n + 1)}>تلاش دوباره</Button>}>
            دریافت نام‌های پیش‌فرض کاراوب ناموفق بود. مقادیر فرم حفظ شده‌اند.
          </Alert>
        )}
        {/* تب اتصال دیتابیس منبع */}
        {ready && tab === "connection" && (
          <Stack spacing={2}>
            <TextField
              select
              label="نوع دیتابیس"
              value={connectionForm.db_type}
              onChange={(e) =>
                setConnectionForm({
                  ...connectionForm,
                  db_type: e.target.value,
                })
              }
              disabled={isSaving}
            >
              {DB_TYPES.map((opt) => (
                <MenuItem key={opt.value} value={opt.value}>
                  {opt.label}
                </MenuItem>
              ))}
            </TextField>
            <TextField
              label="Host"
              value={connectionForm.host}
              onChange={(e) =>
                setConnectionForm({ ...connectionForm, host: e.target.value })
              }
              disabled={isSaving}
            />
            <TextField
              label="Port"
              type="number"
              value={connectionForm.port}
              onChange={(e) =>
                setConnectionForm({
                  ...connectionForm,
                  port: Number(e.target.value),
                })
              }
              disabled={isSaving}
            />
            <TextField
              label="نام دیتابیس"
              value={connectionForm.database_name}
              onChange={(e) =>
                setConnectionForm({
                  ...connectionForm,
                  database_name: e.target.value,
                })
              }
              disabled={isSaving}
            />
            <TextField
              label="نام کاربری"
              value={connectionForm.username}
              onChange={(e) =>
                setConnectionForm({
                  ...connectionForm,
                  username: e.target.value,
                })
              }
              disabled={isSaving}
            />
            <TextField
              label="رمز عبور"
              type="password"
              autoComplete="new-password"
              value={connectionForm.password}
              onChange={(e) =>
                setConnectionForm({
                  ...connectionForm,
                  password: e.target.value,
                })
              }
              disabled={isSaving}
              helperText={
                hasExistingConnection
                  ? "برای حفظ رمز فعلی، این فیلد را خالی بگذارید"
                  : "در دیتابیس Portal به‌صورت رمزنگاری‌شده ذخیره می‌شود"
              }
            />

            {/* پیام نتیجه و دکمه‌های ذخیره، حذف و کشف ساختار دیتابیس */}
            {(result || error) && (
              <Alert severity={error || !result?.success ? "error" : "success"}>
                {error || result.message}
              </Alert>
            )}
            <Stack direction="row" spacing={1.5} sx={{ pt: 1 }}>
              <Button
                variant="contained"
                startIcon={
                  isSaving ? (
                    <CircularProgress size={16} color="inherit" />
                  ) : (
                    <SaveOutlinedIcon />
                  )
                }
                onClick={handleSaveConnection}
                disabled={isSaving}
              >
                {isSaving ? "در حال ذخیره..." : "ذخیره"}
              </Button>
              {hasExistingConnection && (
                <Button
                  color="error"
                  variant="outlined"
                  startIcon={<DeleteOutlineIcon />}
                  onClick={handleDeleteConnection}
                  disabled={isSaving}
                >
                  حذف اتصال
                </Button>
              )}
              {hasExistingConnection && (
                <Button
                  variant="outlined"
                  onClick={() => setSchemaDiscoveryOpen(true)}
                  disabled={saving || !sections.mapping || !sections["attendance-mapping"] || Boolean(sections.mapping.controller || sections["attendance-mapping"].controller)}
                >
                  کشف ساختار دیتابیس
                </Button>
              )}
            </Stack>
          </Stack>
        )}

        {/* تب Mapping ستون‌های جدول پرسنل */}
        {ready && tab === "mapping" && (
          <Box
            // فیلدها دو ستونه (مثل تب «نگاشت مرخصی/ماموریت»)؛ عنوان‌ها، توضیح‌ها، آکاردئون‌ها و دکمه‌ها تمام‌عرض
            sx={{
              display: "grid",
              gridTemplateColumns: { xs: "1fr", md: "repeat(2, 1fr)" },
              columnGap: 2,
              rowGap: 2,
              "& > :not(.MuiTextField-root)": { gridColumn: "1 / -1" },
              "& > .MuiTextField-root .MuiInputBase-root": { height: 40 },
              "& > .MuiTextField-root .MuiInputBase-input": { py: 1 },
            }}
          >
            {/* جدول اصلی پرسنل و ستون‌های پایه */}
            <Typography variant="subtitle2" fontWeight={700}>
              جدول اصلی پرسنل
            </Typography>
            <TextField
              label="نام جدول"
              value={mappingForm.table_name}
              onChange={(e) =>
                setMappingForm({ ...mappingForm, table_name: e.target.value })
              }
              disabled={isSaving}
            />
            <TextField
              label="ستون کد پرسنلی"
              value={mappingForm.personnel_code_column}
              onChange={(e) =>
                setMappingForm({
                  ...mappingForm,
                  personnel_code_column: e.target.value,
                })
              }
              disabled={isSaving}
            />
            <TextField
              label="ستون کد ملی (اختیاری)"
              value={mappingForm.national_code_column}
              onChange={(e) =>
                setMappingForm({
                  ...mappingForm,
                  national_code_column: e.target.value,
                })
              }
              disabled={isSaving}
            />
            <TextField
              label="ستون نام"
              value={mappingForm.first_name_column}
              onChange={(e) =>
                setMappingForm({
                  ...mappingForm,
                  first_name_column: e.target.value,
                })
              }
              disabled={isSaving}
            />
            <TextField
              label="ستون نام خانوادگی"
              value={mappingForm.last_name_column}
              onChange={(e) =>
                setMappingForm({
                  ...mappingForm,
                  last_name_column: e.target.value,
                })
              }
              disabled={isSaving}
            />
            <TextField
              label="ستون موبایل (اختیاری)"
              value={mappingForm.mobile_column}
              onChange={(e) =>
                setMappingForm({
                  ...mappingForm,
                  mobile_column: e.target.value,
                })
              }
              disabled={isSaving}
            />
            <TextField
              label="ستون ایمیل (اختیاری)"
              value={mappingForm.email_column}
              onChange={(e) =>
                setMappingForm({ ...mappingForm, email_column: e.target.value })
              }
              disabled={isSaving}
              helperText="برای «فراموشی رمز عبور» و ارسال بکاپ به ایمیل استفاده می‌شود"
            />
            <TextField
              label="ستون آدرس (اختیاری)"
              value={mappingForm.address_column}
              onChange={(e) =>
                setMappingForm({
                  ...mappingForm,
                  address_column: e.target.value,
                })
              }
              helperText="کاراوب: Address — فقط‌خواندنی در «مشخصات کاربری» پنل پرسنل"
              disabled={isSaving}
            />
            <TextField
              label="ستون تاریخ تولد شمسی (اختیاری — برای کارت «متولدین روز جاری» در داشبورد)"
              value={mappingForm.birth_date_column}
              onChange={(e) =>
                setMappingForm({
                  ...mappingForm,
                  birth_date_column: e.target.value,
                })
              }
              helperText="فرمت مورد انتظار مثل «1370/05/21» یا «13700521»"
              disabled={isSaving}
            />
            <TextField
              label="ستون تاریخ استخدام شمسی (اختیاری — برای بیمه تکمیلی)"
              value={mappingForm.hire_date_column}
              onChange={(e) =>
                setMappingForm({
                  ...mappingForm,
                  hire_date_column: e.target.value,
                })
              }
              helperText="کاراوب: Emp_Date"
              disabled={isSaving}
            />
            <TextField
              label="ستون جنسیت (اختیاری — برای بیمه تکمیلی)"
              value={mappingForm.gender_column}
              onChange={(e) =>
                setMappingForm({
                  ...mappingForm,
                  gender_column: e.target.value,
                })
              }
              helperText="کاراوب: Gender (۱ = مرد، ۲ = زن)"
              disabled={isSaving}
            />
            <TextField
              label="ستون وضعیت فعال/غیرفعال (اختیاری)"
              value={mappingForm.is_active_column}
              onChange={(e) =>
                setMappingForm({
                  ...mappingForm,
                  is_active_column: e.target.value,
                })
              }
              helperText="برای تشخیص ترک کار، ستون معتبر مانند IsActive یا IsCut را انتخاب کنید. بدون این ستون وضعیت پرسنل موجود حفظ می‌شود."
              disabled={isSaving}
            />
            <FormControlLabel
              control={
                <Checkbox
                  checked={mappingForm.is_active_inverted}
                  onChange={(e) =>
                    setMappingForm({
                      ...mappingForm,
                      is_active_inverted: e.target.checked,
                    })
                  }
                  disabled={isSaving}
                />
              }
              label="منطق این ستون برعکس است (مثل IsCut: ۱=غیرفعال، ۰=فعال)"
            />

            <Divider sx={{ my: 1 }} />

            {/* فیلتر شعبه برای دیتابیس پرسنل مشترک */}
            <Typography variant="subtitle2" fontWeight={700}>
              شعبه (اختیاری - برای دیتابیس پرسنل مشترک بین چند سایت)
            </Typography>
            <Stack direction={{ xs: "column", sm: "row" }} spacing={1.5}>
              <TextField
                label="ستون شعبه در جدول پرسنل"
                value={mappingForm.branch_code_column}
                onChange={(e) =>
                  setMappingForm({
                    ...mappingForm,
                    branch_code_column: e.target.value,
                  })
                }
                placeholder="BranchCode"
                disabled={isSaving}
                sx={{ flex: 1 }}
              />
              <TextField
                label="کد شعبه این سایت"
                value={mappingForm.branch_code_value}
                onChange={(e) =>
                  setMappingForm({
                    ...mappingForm,
                    branch_code_value: e.target.value,
                  })
                }
                placeholder="مثلاً 1"
                disabled={isSaving}
                sx={{ flex: 1 }}
              />
            </Stack>
            <Typography variant="caption" color="text.secondary">
              اگر هر دو پر باشند، فقط پرسنلی که مقدار این ستون برابر کد شعبه این
              سایت است همگام‌سازی می‌شوند. هر دو فیلد را با هم پر یا خالی کنید.
              نبود فرد در خروجی شعبه باعث غیرفعال شدن او نمی‌شود.
            </Typography>

            <Divider sx={{ my: 1 }} />

            {/* واحد سازمانی: ستون کد واحد و جدول Lookup نام واحد */}
            <Typography variant="subtitle2" fontWeight={700}>
              واحد سازمانی (اختیاری)
            </Typography>
            <TextField
              label="ستون کد واحد در جدول پرسنل"
              value={mappingForm.department_column}
              onChange={(e) =>
                setMappingForm({
                  ...mappingForm,
                  department_column: e.target.value,
                })
              }
              helperText="مثال: Sec_No"
              disabled={isSaving}
            />
            <Typography variant="caption" color="text.secondary">
              اگر جدول جداگانه‌ای این کد را به نام واقعی واحد ترجمه می‌کند (مثل
              dbo.Sections)، سه فیلد زیر را هم پر کنید تا نام واحدها خودکار
              همگام شود:
            </Typography>
            <TextField
              label="نام جدول Lookup"
              value={mappingForm.department_lookup_table}
              onChange={(e) =>
                setMappingForm({
                  ...mappingForm,
                  department_lookup_table: e.target.value,
                })
              }
              helperText="مثال: dbo.Sections"
              disabled={isSaving}
            />
            <TextField
              label="ستون کد در جدول Lookup"
              value={mappingForm.department_lookup_id_column}
              onChange={(e) =>
                setMappingForm({
                  ...mappingForm,
                  department_lookup_id_column: e.target.value,
                })
              }
              helperText="مثال: Sec_No"
              disabled={isSaving}
            />
            <TextField
              label="ستون نام واحد در جدول Lookup"
              value={mappingForm.department_lookup_name_column}
              onChange={(e) =>
                setMappingForm({
                  ...mappingForm,
                  department_lookup_name_column: e.target.value,
                })
              }
              helperText="مثال: Title"
              disabled={isSaving}
            />

            <Divider sx={{ my: 1 }} />

            {/* تقسیم درخت واحدها بین سایت‌های هم‌منبع (واحدهای ریشه) */}
            <OrgRootFilterSection
              siteId={siteId}
              mappingForm={mappingForm}
              setMappingForm={setMappingForm}
              disabled={isSaving}
            />

            <Divider sx={{ my: 1 }} />

            {/* سمت: ستون کد سمت و جدول Lookup عنوان سمت */}
            <Typography variant="subtitle2" fontWeight={700}>
              سمت / عنوان شغلی (اختیاری)
            </Typography>
            <TextField
              label="ستون کد سمت در جدول پرسنل"
              value={mappingForm.position_column}
              onChange={(e) =>
                setMappingForm({
                  ...mappingForm,
                  position_column: e.target.value,
                })
              }
              helperText="مثال: Pos_No"
              disabled={isSaving}
            />
            <Typography variant="caption" color="text.secondary">
              اگر جدول جداگانه‌ای این کد را به نام واقعی سمت ترجمه می‌کند (مثل
              Position با ستون‌های Pos_No/Title)، سه فیلد زیر را هم پر کنید:
            </Typography>
            <TextField
              label="نام جدول Lookup"
              value={mappingForm.position_lookup_table}
              onChange={(e) =>
                setMappingForm({
                  ...mappingForm,
                  position_lookup_table: e.target.value,
                })
              }
              helperText="مثال: Position"
              disabled={isSaving}
            />
            <TextField
              label="ستون کد در جدول Lookup"
              value={mappingForm.position_lookup_id_column}
              onChange={(e) =>
                setMappingForm({
                  ...mappingForm,
                  position_lookup_id_column: e.target.value,
                })
              }
              helperText="مثال: Pos_No"
              disabled={isSaving}
            />
            <TextField
              label="ستون عنوان سمت در جدول Lookup"
              value={mappingForm.position_lookup_name_column}
              onChange={(e) =>
                setMappingForm({
                  ...mappingForm,
                  position_lookup_name_column: e.target.value,
                })
              }
              helperText="مثال: Title"
              disabled={isSaving}
            />

            <Divider sx={{ my: 1 }} />

            {/* جدول عکس بندانگشتی پرسنل */}
            <Typography variant="subtitle2" fontWeight={700}>
              عکس پرسنل (اختیاری)
            </Typography>
            <Typography variant="caption" color="text.secondary">
              اگر جدول جداگانه‌ای عکس پرسنل را نگه می‌دارد (مثل
              EmployeeExtendedInfo)، سه فیلد اول را پر کنید. برای «بارگذاری عکس
              توسط پرسنل» ستون عکس کوچک هم لازم است.
            </Typography>
            <TextField
              label="نام جدول عکس"
              value={mappingForm.photo_table}
              onChange={(e) =>
                setMappingForm({ ...mappingForm, photo_table: e.target.value })
              }
              helperText="مثال: EmployeeExtendedInfo"
              disabled={isSaving}
            />
            <TextField
              label="ستون کد پرسنلی در جدول عکس"
              value={mappingForm.photo_emp_no_column}
              onChange={(e) =>
                setMappingForm({
                  ...mappingForm,
                  photo_emp_no_column: e.target.value,
                })
              }
              helperText="مثال: Emp_No"
              disabled={isSaving}
            />
            <TextField
              label="ستون عکس (نمایش در پرتال)"
              value={mappingForm.photo_thumbnail_column}
              onChange={(e) =>
                setMappingForm({
                  ...mappingForm,
                  photo_thumbnail_column: e.target.value,
                })
              }
              helperText="مثال: Img (عکس اصلی) یا ThumbnailImg"
              disabled={isSaving}
            />
            <TextField
              label="ستون عکس کوچک"
              value={mappingForm.photo_small_column}
              onChange={(e) =>
                setMappingForm({
                  ...mappingForm,
                  photo_small_column: e.target.value,
                })
              }
              helperText="مثال: ThumbnailImg — هنگام ثبت عکس تأییدشده، عکس کوچک ۸۸×۸۸ مثل کاراوب در این ستون نوشته می‌شود"
              disabled={isSaving}
            />

            <Divider sx={{ my: 1 }} />

            {/* گزارش جذب و ترک کار: فقط برای خواندن آمار از منبع؛ پرسنل قطع‌همکاری‌شده وارد پرتال نمی‌شوند */}
            <Typography variant="subtitle2" fontWeight={700}>
              گزارش جذب و ترک کار (اختیاری)
            </Typography>
            <Typography variant="caption" color="text.secondary">
              این ستون‌ها فقط برای محاسبه‌ی آمار مستقیماً از جدول پرسنل منبع
              خوانده می‌شوند. ستون تاریخ استخدام (بالا) و ستون تاریخ ترک کار
              برای گزارش الزامی‌اند؛ وضعیت فعال/غیرفعال، واحد، جنسیت، تاریخ تولد
              و سمت از همین فرم استفاده می‌شوند.
            </Typography>
            <TextField
              label="ستون تاریخ ترک کار شمسی"
              value={mappingForm.termination_date_column}
              onChange={(e) =>
                setMappingForm({
                  ...mappingForm,
                  termination_date_column: e.target.value,
                })
              }
              helperText="کاراوب: End_Date"
              disabled={isSaving}
            />
            <TextField
              label="ستون علت ترک کار"
              value={mappingForm.termination_reason_column}
              onChange={(e) =>
                setMappingForm({
                  ...mappingForm,
                  termination_reason_column: e.target.value,
                })
              }
              helperText="کاراوب: Cut_Reason (متن آزاد؛ در صفحه‌ی گزارش دسته‌بندی می‌شود)"
              disabled={isSaving}
            />
            <TextField
              label="ماه شروع آمار"
              value={mappingForm.turnover_start_month}
              onChange={(e) =>
                setMappingForm({
                  ...mappingForm,
                  turnover_start_month: e.target.value,
                })
              }
              helperText="ماه شروع کار با سیستم منبع، مثل 1403/06؛ آمار قبل از آن نمایش داده نمی‌شود"
              inputProps={{ dir: "ltr" }}
              disabled={isSaving}
            />
            <TextField
              label="ستون کد مدرک تحصیلی در جدول پرسنل (گزارش ترک کار و «مشخصات کاربری»)"
              value={mappingForm.education_column}
              onChange={(e) =>
                setMappingForm({
                  ...mappingForm,
                  education_column: e.target.value,
                })
              }
              helperText="کاراوب: Grade_No"
              disabled={isSaving}
            />
            <TextField
              label="جدول Lookup مدرک تحصیلی"
              value={mappingForm.education_lookup_table}
              onChange={(e) =>
                setMappingForm({
                  ...mappingForm,
                  education_lookup_table: e.target.value,
                })
              }
              helperText="کاراوب: Grades"
              disabled={isSaving}
            />
            <TextField
              label="ستون کد در جدول Lookup مدرک"
              value={mappingForm.education_lookup_id_column}
              onChange={(e) =>
                setMappingForm({
                  ...mappingForm,
                  education_lookup_id_column: e.target.value,
                })
              }
              helperText="کاراوب: Grade_No"
              disabled={isSaving}
            />
            <TextField
              label="ستون عنوان مدرک در جدول Lookup"
              value={mappingForm.education_lookup_name_column}
              onChange={(e) =>
                setMappingForm({
                  ...mappingForm,
                  education_lookup_name_column: e.target.value,
                })
              }
              helperText="کاراوب: Title"
              disabled={isSaving}
            />
            <Typography variant="caption" color="text.secondary">
              کاراوب برای استخدام مجدد رکورد جدید نمی‌سازد و همان رکورد پرسنل را
              دوباره فعال می‌کند؛ دوره‌های قبلی (ترک کار پیش از برگشت) فقط در
              جدول تاریخچه می‌ماند. با پر کردن دو فیلد زیر، گزارش آن دوره‌ها و
              «استخدام مجدد» را هم حساب می‌کند. جدول تاریخچه باید همان ستون‌های
              جدول پرسنل را داشته باشد.
            </Typography>
            <TextField
              label="جدول تاریخچه‌ی پرسنل"
              value={mappingForm.history_table}
              onChange={(e) =>
                setMappingForm({
                  ...mappingForm,
                  history_table: e.target.value,
                })
              }
              helperText="کاراوب: LogEmployee"
              disabled={isSaving}
            />
            <TextField
              label="ستون زمان تغییر در جدول تاریخچه"
              value={mappingForm.history_order_column}
              onChange={(e) =>
                setMappingForm({
                  ...mappingForm,
                  history_order_column: e.target.value,
                })
              }
              helperText="کاراوب: ChangeDate"
              disabled={isSaving}
            />

            {(result || error) && (
              <Alert severity={error || !result?.success ? "error" : "success"}>
                {error || result.message}
              </Alert>
            )}
            <Stack direction="row" spacing={1.5} sx={{ pt: 1 }}>
              <Button
                variant="contained"
                startIcon={
                  isSaving ? (
                    <CircularProgress size={16} color="inherit" />
                  ) : (
                    <SaveOutlinedIcon />
                  )
                }
                onClick={handleSaveMapping}
                disabled={isSaving}
              >
                {isSaving ? "در حال ذخیره..." : "ذخیره"}
              </Button>
              {hasExistingMapping && (
                <Button
                  color="error"
                  variant="outlined"
                  startIcon={<DeleteOutlineIcon />}
                  onClick={handleDeleteMapping}
                  disabled={isSaving}
                >
                  حذف Mapping
                </Button>
              )}
            </Stack>
          </Box>
        )}

        {/* تب موقعیت GPS و شعاع مجاز سایت */}
        {ready && tab === "gps" && (
          <Stack spacing={2.5}>
            <Alert severity="info">
              اگر هر سه فیلد را پر و ذخیره کنید، «حضور دوره‌ای» و «ثبت ورود/خروج» فقط برای پرسنل این سایت وقتی داخل این شعاع باشند مجاز
              می‌شود. اگر خالی بماند، هیچ محدودیت مکانی برای این سایت اعمال
              نمی‌شود.
            </Alert>
            <Alert severity="warning">
              دقت GPS داخل ساختمان‌های صنعتی معمولاً ضعیف می‌شود (گاهی ۵۰ تا
              ۱۰۰+ متر خطا). حداقل ۱۰۰ تا ۱۵۰ متر شعاع پیشنهاد می‌شود تا پرسنلی
              که واقعاً حاضرند به‌اشتباه رد نشوند.
            </Alert>

            <Stack direction="row" spacing={2}>
              <TextField
                label="عرض جغرافیایی (Latitude)"
                type="number"
                value={gpsForm.gps_latitude}
                onChange={(e) =>
                  setGpsForm({ ...gpsForm, gps_latitude: e.target.value })
                }
                disabled={isSavingGps}
                fullWidth
                inputProps={{ step: "any" }}
              />
              <TextField
                label="طول جغرافیایی (Longitude)"
                type="number"
                value={gpsForm.gps_longitude}
                onChange={(e) =>
                  setGpsForm({ ...gpsForm, gps_longitude: e.target.value })
                }
                disabled={isSavingGps}
                fullWidth
                inputProps={{ step: "any" }}
              />
            </Stack>
            <TextField
              label="شعاع مجاز (متر)"
              type="number"
              value={gpsForm.gps_radius_meters}
              onChange={(e) =>
                setGpsForm({ ...gpsForm, gps_radius_meters: e.target.value })
              }
              disabled={isSavingGps}
              helperText="پیشنهاد: حداقل ۱۰۰ تا ۱۵۰ متر"
              inputProps={{ min: 1 }}
            />

            <Box>
              <Button onClick={handleUseCurrentLocation} disabled={isSavingGps}>
                استفاده از موقعیت فعلی من
              </Button>
            </Box>

            {gpsResult && (
              <Alert severity={gpsResult.success ? "success" : "error"}>
                {gpsResult.message}
              </Alert>
            )}
            <Stack direction="row" spacing={1.5}>
              <Button
                variant="contained"
                startIcon={
                  isSavingGps ? (
                    <CircularProgress size={16} color="inherit" />
                  ) : (
                    <SaveOutlinedIcon />
                  )
                }
                onClick={handleSaveGps}
                disabled={isSavingGps}
              >
                {isSavingGps ? "در حال ذخیره..." : "ذخیره"}
              </Button>
            </Stack>
          </Stack>
        )}

        {/* تب نگاشت جدول تردد دستگاه‌ها */}
        {ready && tab === "attendance-mapping" && (
          <Box
            // فیلدها دو ستونه (مثل تب «نگاشت مرخصی/ماموریت»)؛ عنوان‌ها، توضیح‌ها، آکاردئون‌ها و دکمه‌ها تمام‌عرض
            sx={{
              display: "grid",
              gridTemplateColumns: { xs: "1fr", md: "repeat(2, 1fr)" },
              columnGap: 2,
              rowGap: 2,
              "& > :not(.MuiTextField-root)": { gridColumn: "1 / -1" },
              "& > .MuiTextField-root .MuiInputBase-root": { height: 40 },
              "& > .MuiTextField-root .MuiInputBase-input": { py: 1 },
            }}
          >
            <Alert severity="info">
              اگر تنظیم شود، پرسنل این سایت می‌توانند تردد ماهانه واقعی خودشان
              (از دستگاه‌های حضور و غیاب کارخانه) را در پنل کاربری خودشان ببینند
              — از همین اتصال دیتابیس بالا (تب «اتصال دیتابیس») خوانده می‌شود.
              چون نرم‌افزارهای مختلف حضور و غیاب دستگاهی نام جدول/ستون‌های
              متفاوتی دارند، این‌ها را دقیقاً مطابق دیتابیس واقعی این سایت وارد
              کنید.
            </Alert>
            <Box>
              <Button
                size="small"
                variant="outlined"
                onClick={fillAttendanceWithKara}
                disabled={isSavingAttendanceMapping || !karaDefaults}
              >
                پر کردن همه فیلدهای خالی با نام‌های کاراوب
              </Button>
            </Box>

            <TextField
              label="نام جدول"
              value={attendanceMappingForm.table_name}
              onChange={(e) =>
                setAttendanceMappingForm({
                  ...attendanceMappingForm,
                  table_name: e.target.value,
                })
              }
              disabled={isSavingAttendanceMapping}
              helperText="نام جدولی که رکوردهای خام ورود/خروج دستگاه در آن ذخیره می‌شود"
            />
            <TextField
              label="ستون کد پرسنلی"
              value={attendanceMappingForm.personnel_code_column}
              onChange={(e) =>
                setAttendanceMappingForm({
                  ...attendanceMappingForm,
                  personnel_code_column: e.target.value,
                })
              }
              disabled={isSavingAttendanceMapping}
            />
            <TextField
              select
              label="روش نگاشت تردد"
              value={attendanceMappingForm.mapping_mode}
              onChange={(e) =>
                setAttendanceMappingForm({
                  ...attendanceMappingForm,
                  mapping_mode: e.target.value,
                  date_column: "",
                  time_column: "",
                  enter_date_column: "",
                  enter_time_column: "",
                  exit_date_column: "",
                  exit_time_column: "",
                })
              }
              disabled={isSavingAttendanceMapping}
              helperText="بر اساس ساختار جدول واقعی نرم‌افزار حضور و غیاب این سایت انتخاب کنید"
            >
              <MenuItem value="single_column">
                یک ستون تاریخ + یک ستون ساعت (هر ردیف = یک تردد منفرد)
              </MenuItem>
              <MenuItem value="enter_exit_columns">
                ستون‌های جدای ورود و خروج (هر ردیف = یک نشست کامل)
              </MenuItem>
            </TextField>

            {/* فیلدهای تاریخ/ساعت بسته به روش نگاشت: تک‌ستونی یا ستون‌های جدای ورود و خروج */}
            {attendanceMappingForm.mapping_mode === "single_column" ? (
              <>
                <TextField
                  label="ستون تاریخ"
                  value={attendanceMappingForm.date_column}
                  onChange={(e) =>
                    setAttendanceMappingForm({
                      ...attendanceMappingForm,
                      date_column: e.target.value,
                    })
                  }
                  disabled={isSavingAttendanceMapping}
                  helperText="فرمت مورد انتظار: عدد شمسی فشرده بدون جداکننده، مثل 14050524"
                />
                <TextField
                  label="ستون ساعت"
                  value={attendanceMappingForm.time_column}
                  onChange={(e) =>
                    setAttendanceMappingForm({
                      ...attendanceMappingForm,
                      time_column: e.target.value,
                    })
                  }
                  disabled={isSavingAttendanceMapping}
                  helperText="فرمت مورد انتظار: عدد فشرده بدون جداکننده، مثل 618 برای 06:18 یا 1401 برای 14:01"
                />
              </>
            ) : (
              <>
                <TextField
                  label="ستون تاریخ ورود"
                  value={attendanceMappingForm.enter_date_column}
                  onChange={(e) =>
                    setAttendanceMappingForm({
                      ...attendanceMappingForm,
                      enter_date_column: e.target.value,
                    })
                  }
                  disabled={isSavingAttendanceMapping}
                  helperText="مثلاً enterdate — فرمت: عدد شمسی فشرده، مثل 14050524"
                />
                <TextField
                  label="ستون ساعت ورود"
                  value={attendanceMappingForm.enter_time_column}
                  onChange={(e) =>
                    setAttendanceMappingForm({
                      ...attendanceMappingForm,
                      enter_time_column: e.target.value,
                    })
                  }
                  disabled={isSavingAttendanceMapping}
                  helperText="مثلاً entertime — فرمت: عدد فشرده، مثل 618 یا 1401"
                />
                <TextField
                  label="ستون تاریخ خروج"
                  value={attendanceMappingForm.exit_date_column}
                  onChange={(e) =>
                    setAttendanceMappingForm({
                      ...attendanceMappingForm,
                      exit_date_column: e.target.value,
                    })
                  }
                  disabled={isSavingAttendanceMapping}
                  helperText="مثلاً exitdate"
                />
                <TextField
                  label="ستون ساعت خروج"
                  value={attendanceMappingForm.exit_time_column}
                  onChange={(e) =>
                    setAttendanceMappingForm({
                      ...attendanceMappingForm,
                      exit_time_column: e.target.value,
                    })
                  }
                  disabled={isSavingAttendanceMapping}
                  helperText="مثلاً exittime — اگر کاربری هنوز خروج نزده باشد، این ستون‌ها می‌توانند خالی (NULL) باشند"
                />
              </>
            )}

            {/* جدول تقویم و تعطیلات */}
            <Divider sx={{ my: 1 }} />
            <Typography variant="subtitle2" fontWeight={700}>
              تقویم و تعطیلات (اختیاری)
            </Typography>
            <Typography
              variant="caption"
              color="text.secondary"
              sx={{ mt: -1.5 }}
            >
              اگر پر شود، روزهای تعطیل در گزارش تردد با رنگ قرمز مشخص می‌شوند.
              یک جدول با یک ردیف به‌ازای هر (سال، ماه شمسی) و ستون‌های روز
              شماره‌گذاری‌شده (مثلاً D1 تا D31) — هر ستون روز، صفر یعنی روز عادی
              و هر عدد غیرصفر یعنی آن روز تعطیل است.
            </Typography>
            <TextField
              label="نام جدول تقویم"
              value={attendanceMappingForm.calendar_table_name}
              onChange={(e) =>
                setAttendanceMappingForm({
                  ...attendanceMappingForm,
                  calendar_table_name: e.target.value,
                })
              }
              disabled={isSavingAttendanceMapping}
            />
            <TextField
              label="ستون سال"
              value={attendanceMappingForm.calendar_year_column}
              onChange={(e) =>
                setAttendanceMappingForm({
                  ...attendanceMappingForm,
                  calendar_year_column: e.target.value,
                })
              }
              disabled={isSavingAttendanceMapping}
              helperText="ستونی که سال شمسی را دارد (مثلاً 1405)"
            />
            <TextField
              label="ستون ماه"
              value={attendanceMappingForm.calendar_month_column}
              onChange={(e) =>
                setAttendanceMappingForm({
                  ...attendanceMappingForm,
                  calendar_month_column: e.target.value,
                })
              }
              disabled={isSavingAttendanceMapping}
              helperText="ستونی که شماره ماه شمسی را دارد (۱ تا ۱۲)"
            />
            <TextField
              label="پیشوند ستون‌های روز"
              value={attendanceMappingForm.calendar_day_column_prefix}
              onChange={(e) =>
                setAttendanceMappingForm({
                  ...attendanceMappingForm,
                  calendar_day_column_prefix: e.target.value,
                })
              }
              disabled={isSavingAttendanceMapping}
              helperText='مثلاً "D" اگر ستون‌ها D1، D2، ... D31 نامگذاری شده‌اند'
            />
            <TextField
              label="ستون شعبه تقویم (اختیاری)"
              value={attendanceMappingForm.calendar_branch_column}
              onChange={(e) =>
                setAttendanceMappingForm({
                  ...attendanceMappingForm,
                  calendar_branch_column: e.target.value,
                })
              }
              disabled={isSavingAttendanceMapping}
              helperText='برای تقویم مشترک بین چند شعبه (کاراوب: "BranchCode") - مقدارش «کد شعبه این سایت» در نگاشت پرسنل است'
            />

            {/* ستون‌های تکمیلی کاراوب برای گزارش تردد */}
            <KaraSchemaAccordion
              title="مرخصی/ماموریت، تعطیل و غیبت در گزارش تردد (کاراوب)"
              description="جدول، کد پرسنلی، تاریخ و ساعت تردد همان نگاشت بالای همین صفحه است. با نگاشت ستون وضعیت (Status)، مرخصی/ماموریت ساعتی در گزارش دیده می‌شود؛ با کارکرد روزانه و شیفت‌ها، روزهای غیرکاری شیفتی «تعطیل» می‌شوند؛ بقیه ستون‌ها برای اعمال درخواست ساعتی روی تردد لازم‌اند. هر بخش فقط وقتی نگاشت شود فعال است."
              values={attendanceMappingForm.kara_schema}
              defaults={karaDefaults?.attendance}
              onChange={(next) =>
                setAttendanceMappingForm({
                  ...attendanceMappingForm,
                  kara_schema: next,
                })
              }
              disabled={isSavingAttendanceMapping}
            />

            {attendanceMappingResult && (
              <Alert
                severity={attendanceMappingResult.success ? "success" : "error"}
              >
                {attendanceMappingResult.message}
              </Alert>
            )}
            <Stack direction="row" spacing={1.5} sx={{ pt: 1 }}>
              <Button
                variant="contained"
                startIcon={
                  isSavingAttendanceMapping ? (
                    <CircularProgress size={16} color="inherit" />
                  ) : (
                    <SaveOutlinedIcon />
                  )
                }
                onClick={handleSaveAttendanceMapping}
                disabled={isSavingAttendanceMapping}
              >
                {isSavingAttendanceMapping ? "در حال ذخیره..." : "ذخیره"}
              </Button>
              {hasExistingAttendanceMapping && (
                <Button
                  color="error"
                  variant="outlined"
                  startIcon={<DeleteOutlineIcon />}
                  onClick={handleDeleteAttendanceMapping}
                  disabled={isSavingAttendanceMapping}
                >
                  حذف نگاشت
                </Button>
              )}
            </Stack>
          </Box>
        )}

        {/* تب نگاشت جدول درخواست‌های مرخصی/ماموریت (WF_Requests) و جداول مرجع؛
            هر بخش آرایه‌ای از [کلید فرم، برچسب] است که به TextField تبدیل می‌شود */}
        {ready && tab === "leave-mapping" && (
          <Stack spacing={2}>
            <Alert
              severity="info"
              action={
                <Button
                  color="inherit"
                  size="small"
                  onClick={() =>
                    navigate(`/leave-requests/settings?site=${siteId}`)
                  }
                >
                  باز کردن
                </Button>
              }
            >
              نوع‌های درخواست، تأییدکننده هر واحد و مسئول نیروی انسانی (تأیید
              نهایی تردد فراموش‌شده) در صفحه «تنظیمات درخواست مرخصی/ماموریت»
              تعیین می‌شوند.
            </Alert>
            <Typography variant="body2" color="text.secondary">
              نام جدول/ستون‌های جدول خام WF_Requests این سایت، به‌همراه جدول‌های
              مرجع مرتبط - مقادیر پیش‌فرض دقیقاً مطابق نمونه‌ی بررسی‌شده است؛
              فقط اگر نصب شما نام‌گذاری متفاوتی دارد تغییر دهید.
            </Typography>
            <Box>
              <Button
                size="small"
                variant="outlined"
                onClick={fillLeaveWithKara}
                disabled={isSavingLeaveMapping || !karaDefaults}
              >
                پر کردن همه فیلدهای خالی با نام‌های کاراوب
              </Button>
            </Box>

            <Divider textAlign="right">اتصال پایه</Divider>
            <Stack direction="row" flexWrap="wrap" useFlexGap spacing={1.5}>
              {[
                ["table_name", "نام جدول"],
                ["request_id_column", "ستون شناسه درخواست"],
                ["emp_no_column", "ستون کد پرسنلی"],
                ["submitting_date_column", "ستون تاریخ ثبت"],
                ["card_no_column", "ستون Card_No"],
              ].map(([key, label]) => (
                <TextField
                  key={key}
                  size="small"
                  label={label}
                  value={leaveMappingForm[key] || ""}
                  onChange={(e) =>
                    setLeaveMappingForm({
                      ...leaveMappingForm,
                      [key]: e.target.value,
                    })
                  }
                  disabled={isSavingLeaveMapping}
                  sx={{ minWidth: 220 }}
                />
              ))}
            </Stack>

            <Divider textAlign="right">تاریخ/ساعت درخواست</Divider>
            <Stack direction="row" flexWrap="wrap" useFlexGap spacing={1.5}>
              {[
                ["start_date_column", "ستون تاریخ شروع"],
                ["end_date_column", "ستون تاریخ پایان"],
                ["start_hour_column", "ستون ساعت شروع"],
                ["end_hour_column", "ستون ساعت پایان"],
                ["duration_column", "ستون مدت"],
                ["persian_start_date_column", "ستون تاریخ شمسی شروع"],
              ].map(([key, label]) => (
                <TextField
                  key={key}
                  size="small"
                  label={label}
                  value={leaveMappingForm[key] || ""}
                  onChange={(e) =>
                    setLeaveMappingForm({
                      ...leaveMappingForm,
                      [key]: e.target.value,
                    })
                  }
                  disabled={isSavingLeaveMapping}
                  sx={{ minWidth: 220 }}
                />
              ))}
            </Stack>

            <Divider textAlign="right">تأیید/رد</Divider>
            <Stack direction="row" flexWrap="wrap" useFlexGap spacing={1.5}>
              {[
                ["is_final_approved_column", "ستون تأیید نهایی"],
                ["approval_by_manager_column", "ستون تأییدکننده"],
                ["approval_date_column", "ستون تاریخ تأیید"],
                ["cur_emp_no_column", "ستون تأییدکننده فعلی"],
                ["manager_idea_column", "ستون نظر تأییدکننده"],
              ].map(([key, label]) => (
                <TextField
                  key={key}
                  size="small"
                  label={label}
                  value={leaveMappingForm[key] || ""}
                  onChange={(e) =>
                    setLeaveMappingForm({
                      ...leaveMappingForm,
                      [key]: e.target.value,
                    })
                  }
                  disabled={isSavingLeaveMapping}
                  sx={{ minWidth: 220 }}
                />
              ))}
            </Stack>

            <Divider textAlign="right">سایر</Divider>
            <Stack direction="row" flexWrap="wrap" useFlexGap spacing={1.5}>
              {[
                ["operations_id_column", "ستون نوع عملیات"],
                ["description_column", "ستون توضیحات"],
                ["is_first_time_shift_column", "ستون IsFirstTimeShift"],
                ["application_id_column", "ستون ApplicationId"],
                ["source_column", "ستون مبدأ (ماموریت)"],
                ["destination_column", "ستون مقصد (ماموریت)"],
                ["action_id_column", "ستون ActionId (اختیاری)"],
              ].map(([key, label]) => (
                <TextField
                  key={key}
                  size="small"
                  label={label}
                  value={leaveMappingForm[key] || ""}
                  onChange={(e) =>
                    setLeaveMappingForm({
                      ...leaveMappingForm,
                      [key]: e.target.value,
                    })
                  }
                  disabled={isSavingLeaveMapping}
                  sx={{ minWidth: 220 }}
                />
              ))}
            </Stack>

            <Divider textAlign="right">
              دیتابیس/جدول مشترک بین چند سایت (اختیاری)
            </Divider>
            <Stack direction="row" spacing={1.5}>
              <TextField
                size="small"
                label="ستون BranchCode"
                value={leaveMappingForm.branch_code_column || ""}
                onChange={(e) =>
                  setLeaveMappingForm({
                    ...leaveMappingForm,
                    branch_code_column: e.target.value || null,
                  })
                }
                disabled={isSavingLeaveMapping}
              />
              <TextField
                size="small"
                type="number"
                label="مقدار BranchCode این سایت"
                value={leaveMappingForm.branch_code_value ?? ""}
                onChange={(e) =>
                  setLeaveMappingForm({
                    ...leaveMappingForm,
                    branch_code_value:
                      e.target.value === "" ? null : Number(e.target.value),
                  })
                }
                disabled={isSavingLeaveMapping}
              />
            </Stack>

            <Divider textAlign="right">
              جدول مرجع WF_Action (اختیاری - پیشنهاد خودکار نوع‌ها)
            </Divider>
            <Stack direction="row" flexWrap="wrap" useFlexGap spacing={1.5}>
              {[
                ["action_lookup_table_name", "نام جدول مرجع (WF_Action)"],
                ["action_lookup_id_column", "ستون ActionId در جدول مرجع"],
                ["action_lookup_desc_column", "ستون عنوان فارسی (Fdesc)"],
              ].map(([key, label]) => (
                <TextField
                  key={key}
                  size="small"
                  label={label}
                  value={leaveMappingForm[key] || ""}
                  onChange={(e) =>
                    setLeaveMappingForm({
                      ...leaveMappingForm,
                      [key]: e.target.value,
                    })
                  }
                  disabled={isSavingLeaveMapping}
                  sx={{ minWidth: 220 }}
                />
              ))}
            </Stack>

            <Divider textAlign="right">
              جدول مرجع WF_OperationTypes (اختیاری - نوع عملیات واقعی)
            </Divider>
            <Stack direction="row" flexWrap="wrap" useFlexGap spacing={1.5}>
              {[
                [
                  "operation_lookup_table_name",
                  "نام جدول مرجع (WF_OperationTypes)",
                ],
                ["operation_lookup_id_column", "ستون OperationId در جدول مرجع"],
                ["operation_lookup_desc_column", "ستون عنوان فارسی (Name)"],
              ].map(([key, label]) => (
                <TextField
                  key={key}
                  size="small"
                  label={label}
                  value={leaveMappingForm[key] || ""}
                  onChange={(e) =>
                    setLeaveMappingForm({
                      ...leaveMappingForm,
                      [key]: e.target.value,
                    })
                  }
                  disabled={isSavingLeaveMapping}
                  sx={{ minWidth: 220 }}
                />
              ))}
            </Stack>

            <Divider textAlign="right">
              جدول کارت‌ها (WF_Cards - عنوان سفارشی هر شعبه، مثل خودِ کاراوب)
            </Divider>
            <Stack direction="row" flexWrap="wrap" useFlexGap spacing={1.5}>
              {[
                ["card_lookup_table_name", "نام جدول مرجع (WF_Cards)"],
                ["card_lookup_id_column", "ستون Card_No در جدول مرجع"],
                ["card_lookup_desc_column", "ستون عنوان فارسی (Title)"],
              ].map(([key, label]) => (
                <TextField
                  key={key}
                  size="small"
                  label={label}
                  value={leaveMappingForm[key] || ""}
                  onChange={(e) =>
                    setLeaveMappingForm({
                      ...leaveMappingForm,
                      [key]: e.target.value,
                    })
                  }
                  disabled={isSavingLeaveMapping}
                  sx={{ minWidth: 220 }}
                />
              ))}
            </Stack>

            <Divider textAlign="right">
              تعیین خودکار تأییدکننده (زنجیره پرسنل ← بخش ← مدیر بخش)
            </Divider>
            <Typography variant="caption" color="text.secondary">
              اگر این جدول‌ها تنظیم باشند، سیستم به‌طور خودکار مدیر بخشِ پرسنلِ
              درخواست‌دهنده را به‌عنوان تأییدکننده تعیین می‌کند - دقیقاً مطابق
              منطق واقعی نرم‌افزار ورود/خروج. اگر کسی خودش مدیر بخش خودش باشد
              (نمی‌تواند تأییدکننده خودش باشد)، خودکار به مدیرِ بخش بالادستی
              صعود می‌کند. اگر خالی بماند یا پیدا نشود، به تخصیص دستی (تب
              «تأییدکننده هر واحد» در تنظیمات درخواست مرخصی/ماموریت) برمی‌گردد.
            </Typography>
            <Stack direction="row" flexWrap="wrap" useFlexGap spacing={1.5}>
              {[
                ["employee_table_name", "نام جدول پرسنل (Employee)"],
                ["employee_emp_no_column", "ستون کد پرسنلی در جدول پرسنل"],
                ["employee_sec_no_column", "ستون شماره بخش در جدول پرسنل"],
                ["section_table_name", "نام جدول بخش‌ها (Sections)"],
                ["section_sec_no_column", "ستون شماره بخش در جدول بخش‌ها"],
                ["section_manager_emp_no_column", "ستون کد پرسنلی مدیر بخش"],
                [
                  "section_parent_column",
                  "ستون بخش بالادستی (برای صعود وقتی مدیر خودشه)",
                ],
              ].map(([key, label]) => (
                <TextField
                  key={key}
                  size="small"
                  label={label}
                  value={leaveMappingForm[key] || ""}
                  onChange={(e) =>
                    setLeaveMappingForm({
                      ...leaveMappingForm,
                      [key]: e.target.value,
                    })
                  }
                  disabled={isSavingLeaveMapping}
                  sx={{ minWidth: 220 }}
                />
              ))}
            </Stack>

            <Divider textAlign="right">
              جدول WF_Reviews (نظر واقعی تأییدکننده)
            </Divider>
            <Typography variant="caption" color="text.secondary">
              کشف شده با بررسی داده واقعی: نظر واقعی تأییدکننده در ستون
              ManagerIdea ذخیره نمی‌شود - در این جدول جداگانه (یک ردیف به‌ازای
              هر تصمیم) ذخیره می‌شود. ReviewType تصمیم را نشان نمی‌دهد؛ کاراوب
              برای تأیید و رد، هر دو، همین یک مقدار ثابت (۴) را می‌نویسد و تصمیم
              واقعی فقط در IsFinalApproved ذخیره می‌شود.
            </Typography>
            <Stack direction="row" flexWrap="wrap" useFlexGap spacing={1.5}>
              {[
                ["wf_reviews_table_name", "نام جدول (WF_Reviews)"],
                ["wf_reviews_request_id_column", "ستون شناسه درخواست"],
                [
                  "wf_reviews_reviewed_emp_no_column",
                  "ستون کد پرسنلی تأییدکننده",
                ],
                ["wf_reviews_description_column", "ستون متن نظر"],
                ["wf_reviews_type_column", "ستون نوع تصمیم"],
                ["wf_reviews_date_column", "ستون تاریخ تصمیم"],
                [
                  "wf_reviews_show_to_personal_column",
                  "ستون قابل‌نمایش به پرسنل",
                ],
                ["wf_attachment_table_name", "جدول پیوست‌ها (برای حذف)"],
                ["wf_moveup_table_name", "جدول صعود خودکار (برای حذف)"],
                [
                  "wf_parallel_approval_table_name",
                  "جدول تأیید موازی (برای حذف)",
                ],
              ].map(([key, label]) => (
                <TextField
                  key={key}
                  size="small"
                  label={label}
                  value={leaveMappingForm[key] || ""}
                  onChange={(e) =>
                    setLeaveMappingForm({
                      ...leaveMappingForm,
                      [key]: e.target.value,
                    })
                  }
                  disabled={isSavingLeaveMapping}
                  sx={{ minWidth: 220 }}
                />
              ))}
              {/* مقدار ثابت ReviewType؛ کاراوب برای تأیید و رد هر دو همین مقدار را می‌نویسد
                  و تصمیم واقعی فقط در IsFinalApproved ذخیره می‌شود */}
              <TextField
                size="small"
                type="number"
                label="مقدار ثابت ReviewType (کاراوب=۴)"
                value={leaveMappingForm.wf_reviews_approved_type_value ?? ""}
                onChange={(e) =>
                  setLeaveMappingForm({
                    ...leaveMappingForm,
                    wf_reviews_approved_type_value:
                      e.target.value === "" ? null : Number(e.target.value),
                  })
                }
                disabled={isSavingLeaveMapping}
              />
            </Stack>

            {/* ستون‌های تکمیلی کاراوب برای ثبت مرخصی/ماموریت در کارکرد */}
            <KaraSchemaAccordion
              title="نگاشت ثبت مرخصی/ماموریت در کارکرد کاراوب"
              description="ثبت مرخصی/ماموریت روزانه در کارکرد فقط وقتی فعال است که «کاربران کاراوب» و «مرخصی/ماموریت روزانه» نگاشت شده باشند. برای ساعتی، ستون‌های تکمیلی تردد در تب «نگاشت تردد» هم لازم است. جدول تردد دوباره اینجا نگاشت نمی‌شود."
              values={leaveMappingForm.kara_schema}
              defaults={karaDefaults?.leave}
              onChange={(next) =>
                setLeaveMappingForm({ ...leaveMappingForm, kara_schema: next })
              }
              disabled={isSavingLeaveMapping}
            />

            {leaveMappingResult && (
              <Alert
                severity={leaveMappingResult.success ? "success" : "error"}
              >
                {leaveMappingResult.message}
              </Alert>
            )}
            <Stack direction="row" spacing={1.5} sx={{ pt: 1 }}>
              <Button
                variant="contained"
                startIcon={
                  isSavingLeaveMapping ? (
                    <CircularProgress size={16} color="inherit" />
                  ) : (
                    <SaveOutlinedIcon />
                  )
                }
                onClick={handleSaveLeaveMapping}
                disabled={isSavingLeaveMapping}
              >
                {isSavingLeaveMapping ? "در حال ذخیره..." : "ذخیره"}
              </Button>
              {hasExistingLeaveMapping && (
                <Button
                  color="error"
                  variant="outlined"
                  startIcon={<DeleteOutlineIcon />}
                  onClick={handleDeleteLeaveMapping}
                  disabled={isSavingLeaveMapping}
                >
                  حذف نگاشت
                </Button>
              )}
            </Stack>
          </Stack>
        )}
      </Card>

      {/* دیالوگ کشف ساختار دیتابیس منبع و پیشنهاد ستون‌ها */}
      <SchemaDiscoveryDialog
        open={schemaDiscoveryOpen}
        onClose={() => setSchemaDiscoveryOpen(false)}
        siteId={siteId}
        onApplySuggestion={handleApplySuggestion}
      />
    </Box>
  );
}
