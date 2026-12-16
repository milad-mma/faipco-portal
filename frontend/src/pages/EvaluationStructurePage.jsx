/**
 * صفحه‌ی ساختار ارزیابی عملکرد یک سایت: تعیین می‌کند چه کسی چه کسی را ارزیابی می‌کند.
 * شامل مدیران (با فهرست صریح ارزیابی‌شوندگان)، سرپرست هر واحد، سرشیفت‌های واحد و تخصیص پرسنل به سرشیفت‌ها.
 * این انتساب‌ها مستقل از نقش‌ها و مجوزهای عمومی سیستم هستند.
 */
import { useEffect, useMemo, useRef, useState } from "react";
import {
  Accordion,
  AccordionDetails,
  AccordionSummary,
  Alert,
  Box,
  Button,
  Chip,
  IconButton,
  MenuItem,
  Stack,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
  TextField,
  Typography,
} from "@mui/material";
import ExpandMoreOutlinedIcon from "@mui/icons-material/ExpandMoreOutlined";
import HelpOutlineOutlinedIcon from "@mui/icons-material/HelpOutlineOutlined";
import SupervisorAccountOutlinedIcon from "@mui/icons-material/SupervisorAccountOutlined";
import DeleteOutlineIcon from "@mui/icons-material/DeleteOutline";
import AddOutlinedIcon from "@mui/icons-material/AddOutlined";
import { apiClient } from "../api/client";
import { fetchSites } from "../api/sites";
import { fetchEmployees } from "../api/employees";
import EmployeePicker from "../components/EmployeePicker";
import ManagerTargetPicker from "../components/ManagerTargetPicker";
import InlineTitleEdit from "../components/InlineTitleEdit";
import {
  addManager,
  addManagerTarget,
  addShiftLead,
  fetchEvaluationSiteStructure,
  removeDepartmentSupervisor,
  removeManager,
  removeManagerTarget,
  removeShiftAssignment,
  removeShiftLead,
  setDepartmentSupervisor,
  setShiftAssignment,
  updateManagerTitle,
} from "../api/evaluationStructure";
import EvaluationExemptionsSection from "../components/EvaluationExemptionsSection";

// Chip نام و کد پرسنلی یک فرد با دکمه‌ی حذف (onRemove)
function PersonChip({ origin, employee, onRemove }) {
  return (
    <Chip
      label={`${employee.first_name} ${employee.last_name} (${employee.personnel_code})${origin ? " · "+origin : ""}`}
      onDelete={onRemove}
      sx={{ mb: 0.5 }}
    />
  );
}

/**
 * کارت Accordion یک مدیر: عنوان قابل‌ویرایش، تعداد و فهرست افراد تحت ارزیابی، افزودن/حذف فرد و حذف مدیر.
 * ورودی: siteId، manager، onChanged (بارگذاری مجدد ساختار) و onError.
 */
function ManagerCard({ sites, siteId, manager, onChanged, onError, refreshKey }) {
  const [source, setSource] = useState(siteId);
  const [suggestions, setSuggestions] = useState(null);
  const targetEmployeeIds = manager.assignments.map((a) => a.target_employee.id);  // شناسه‌ی افراد فعلی تحت ارزیابی، برای حذف از گزینه‌های انتخابگر

  // عنوان مدیر را ذخیره می‌کند
  async function handleUpdateTitle(newTitle) {
    try {
      await updateManagerTitle(manager.id, newTitle);
      onChanged();
    } catch (err) {
      onError(err.response?.data?.detail || "ذخیره عنوان مدیر با خطا مواجه شد.");
    }
  }

  // فرد انتخاب‌شده را به فهرست ارزیابی‌شوندگان مدیر اضافه می‌کند
  async function handleAddTarget(employee) {
    try {
      await addManagerTarget(manager.id, employee.id);
      onChanged();
    } catch (err) {
      onError(err.response?.data?.detail || "افزودن فرد به فهرست ارزیابی این مدیر با خطا مواجه شد.");
    }
  }

  // فرد را از فهرست ارزیابی‌شوندگان مدیر حذف می‌کند
  async function handleRemoveTarget(targetEmployeeId) {
    try {
      await removeManagerTarget(manager.id, targetEmployeeId);
      onChanged();
    } catch (err) {
      onError(err.response?.data?.detail || "حذف فرد از فهرست این مدیر با خطا مواجه شد.");
    }
  }

  // مدیر را حذف می‌کند؛ stopPropagation مانع باز/بسته شدن Accordion می‌شود
  async function handleRemoveManager(e) {
    e.stopPropagation();
    try {
      await removeManager(manager.id);
      onChanged();
    } catch (err) {
      onError(err.response?.data?.detail || "حذف مدیر با خطا مواجه شد.");
    }
  }

  return (
    <Accordion disableGutters variant="outlined" sx={{ mb: 1 }}>
      <AccordionSummary expandIcon={<ExpandMoreOutlinedIcon />}>
        <Stack direction="row" spacing={1.5} alignItems="center" sx={{ width: "100%" }}>
          <Typography fontWeight={700}>
            {manager.employee.first_name} {manager.employee.last_name}
          </Typography>
          {/* کلیک روی ویرایش عنوان، Accordion را باز/بسته نمی‌کند */}
          <Box onClick={(e) => e.stopPropagation()}>
            <InlineTitleEdit
              title={manager.title || "بدون عنوان (کلیک برای تعیین، مثلاً «مدیر تولید»)"}
              onSave={handleUpdateTitle}
              variant="caption"
            />
          </Box>
          <Chip size="small" label={`${manager.assignments.length} نفر تحت ارزیابی`} />
          <Box sx={{ flexGrow: 1 }} />
          <IconButton size="small" onClick={handleRemoveManager}>
            <DeleteOutlineIcon fontSize="small" />
          </IconButton>
        </Stack>
      </AccordionSummary>
      <AccordionDetails>
        <Typography variant="caption" color="text.secondary" sx={{ display: "block", mb: 1 }}>
          این مدیر دقیقاً همین افراد زیر را ارزیابی می‌کند - می‌توانید هر پرسنلی از کل سایت (از هر
          واحدی، حتی سرپرست یک واحد یا یک مدیر دیگر) اضافه کنید.
        </Typography>
        <Stack direction="row" flexWrap="wrap" useFlexGap sx={{ mb: 1 }}>
          {/* فهرست افراد تحت ارزیابی مدیر */}
          {manager.assignments.length === 0 ? (
            <Typography variant="body2" color="text.secondary">
              هنوز هیچ‌کس به این مدیر تخصیص داده نشده است.
            </Typography>
          ) : (
            manager.assignments.map((a) => (
              <PersonChip
                key={a.target_employee.id}
                origin={a.target_employee.site_id !== siteId && sites.find(s=>s.id===a.target_employee.site_id)?.name}
                employee={a.target_employee}
                onRemove={() => handleRemoveTarget(a.target_employee.id)}
              />
            ))
          )}
        </Stack>
        {/* انتخابگر افزودن فرد از کل پرسنل سایت */}
        {sites.length > 1 && <Stack spacing={1.5} sx={{my:2}}>
          <TextField select size="small" label="سایت محل کار ارزیابی‌شونده" value={source}
            onChange={event=>{ setSource(event.target.value); setSuggestions(null); }}>
            {sites.map(s=><MenuItem key={s.id} value={s.id}>{s.name}</MenuItem>)}
          </TextField>
          {source !== siteId && <>
            <Alert severity="info">با انتخاب فرد، فرم و معافیت او برای دوره‌های جدید در همین سایت تعیین می‌شود. نقش او در ارزیابی تیم خودش حفظ می‌شود.</Alert>
            <Button onClick={async ()=>{
              try {
                const {data}=await apiClient.get(`/performance/managers/${manager.id}/suggestions/${source}`);
                setSuggestions({source,data});
              } catch { onError("دریافت پیشنهاد کاراوب ممکن نشد. دسترسی هر دو سایت را بررسی کنید."); }
            }}>پیشنهاد مدیران از کاراوب</Button>
            {suggestions?.source===source && <Box>
              {!suggestions.data.length && <Typography variant="body2">مدیر مرتبطی پیدا نشد یا اطلاعات کاراوب در دسترس نیست. از جست‌وجوی دستی استفاده کنید.</Typography>}
              {suggestions.data.map(e=><Chip key={e.id} disabled={targetEmployeeIds.includes(e.id)}
                label={`افزودن ${e.first_name} ${e.last_name} (${e.personnel_code})`} onClick={()=>handleAddTarget(e)}/>)}
            </Box>}
          </>}
        </Stack>}
        <ManagerTargetPicker
          key={source}
          siteId={source}
          managerEmployeeId={manager.employee.id}
          excludeIds={targetEmployeeIds}
          onSelect={handleAddTarget}
          refreshKey={refreshKey}
        />
      </AccordionDetails>
    </Accordion>
  );
}

/**
 * فرم افزودن مدیر جدید: ابتدا فقط یک دکمه، با باز شدن فیلد عنوان اختیاری و انتخابگر پرسنل.
 * ورودی: siteId، onAdded و onError.
 */
function AddManagerForm({ siteId, onAdded, onError }) {
  const [isOpen, setIsOpen] = useState(false);  // آیا فرم باز است (در غیر این صورت فقط دکمه نمایش داده می‌شود)
  const [title, setTitle] = useState("");

  // فرد انتخاب‌شده را با عنوان واردشده به‌عنوان مدیر اضافه می‌کند و فرم را می‌بندد
  async function handleSelect(employee) {
    try {
      await addManager(siteId, employee.id, title.trim() || null);
      setTitle("");
      setIsOpen(false);
      onAdded();
    } catch (err) {
      onError(err.response?.data?.detail || "افزودن مدیر با خطا مواجه شد.");
    }
  }

  if (!isOpen) {
    return (
      <Button startIcon={<AddOutlinedIcon />} onClick={() => setIsOpen(true)}>
        افزودن مدیر جدید
      </Button>
    );
  }

  return (
    <Stack spacing={1.5} sx={{ p: 2, border: "1px solid", borderColor: "divider", borderRadius: 2 }}>
      <TextField
        size="small"
        label="عنوان (اختیاری - مثلاً «مدیر تولید»)"
        value={title}
        onChange={(e) => setTitle(e.target.value)}
      />
      <EmployeePicker siteId={siteId} label="انتخاب فرد از پرسنل سایت" onSelect={handleSelect} />
      <Button size="small" onClick={() => setIsOpen(false)} sx={{ alignSelf: "start" }}>
        انصراف
      </Button>
    </Stack>
  );
}

/**
 * جدول تخصیص پرسنل یک واحد به سرشیفت‌ها (سرشیفت‌ها و سرپرست از فهرست کنار گذاشته می‌شوند).
 * ورودی: siteId، department و onAssign(employeeId, shiftLeadId)؛ مقدار خالی یعنی حذف تخصیص.
 */
function DepartmentShiftAssignmentTable({ siteId, department, onAssign, managerOf, refreshKey }) {
  const [employees, setEmployees] = useState(null);  // پرسنل قابل تخصیص؛ null = در حال بارگذاری
  const shiftLeadEmployeeIds = department.shift_leads.map((sl) => sl.employee.id);
  const supervisorId = department.supervisor?.id;

  // دریافت پرسنل واحد (حداکثر ۲۰۰ نفر) و حذف سرشیفت‌ها و سرپرست از فهرست؛ با هر تغییر ساختار (refreshKey) تازه می‌شود
  useEffect(() => {
    let cancelled = false;
    fetchEmployees({ siteId, departmentIds: [department.id], pageSize: 200 })
      .then((data) => {
        if (cancelled) return;
        setEmployees(
          (data.items || []).filter((e) => !shiftLeadEmployeeIds.includes(e.id) && e.id !== supervisorId)
        );
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [siteId, department.id, refreshKey]);

  // شناسه‌ی سرشیفت فعلی پرسنل را برمی‌گرداند؛ رشته‌ی خالی = تخصیص‌نیافته
  function currentShiftLeadFor(employeeId) {
    const assignment = department.shift_assignments.find((a) => a.employee.id === employeeId);
    return assignment ? assignment.shift_lead_id : "";
  }

  if (employees === null) return null;

  return (
    <TableContainer>
      <Table size="small">
        <TableHead>
          <TableRow>
            <TableCell>پرسنل</TableCell>
            <TableCell>سرشیفت</TableCell>
          </TableRow>
        </TableHead>
        <TableBody>
          {employees.map((employee) => (
            <TableRow key={employee.id}>
              <TableCell>
                {employee.first_name} {employee.last_name} ({employee.personnel_code})
              </TableCell>
              <TableCell>
                {/* فردی که زیر نظر یک مدیر است، توسط سرشیفت ارزیابی نمی‌شود */}
                {managerOf[employee.id] ? (
                  <Chip size="small" color="secondary" variant="outlined" label={`زیر نظر ${managerOf[employee.id]}`} />
                ) : (
                <TextField
                  select
                  size="small"
                  value={currentShiftLeadFor(employee.id)}
                  onChange={(e) => onAssign(employee.id, e.target.value)}
                  sx={{ minWidth: 180 }}
                >
                  <MenuItem value="">— تخصیص‌نیافته —</MenuItem>
                  {department.shift_leads.map((sl) => (
                    <MenuItem key={sl.id} value={sl.id}>
                      {sl.employee.first_name} {sl.employee.last_name}
                    </MenuItem>
                  ))}
                </TextField>
                )}
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </TableContainer>
  );
}

/**
 * کارت Accordion یک واحد سازمانی: تعیین/حذف سرپرست، مدیریت سرشیفت‌ها و تخصیص پرسنل به سرشیفت‌ها.
 * ورودی: siteId، department، onChanged و onError.
 */
function DepartmentCard({ siteId, department, onChanged, onError, managerOf, movedToManagers, refreshKey }) {
  const hasShiftLeads = department.shift_leads.length > 0;  // با وجود سرشیفت، بخش تخصیص پرسنل نمایش داده می‌شود
  const assignedEmployeeIds = department.shift_leads.map((sl) => sl.employee.id);  // شناسه‌ی سرشیفت‌های فعلی، برای حذف از انتخابگر

  // فرد انتخاب‌شده را سرپرست واحد می‌کند
  async function handleSetSupervisor(employee) {
    try {
      await setDepartmentSupervisor(department.id, employee.id);
      onChanged();
    } catch (err) {
      onError(err.response?.data?.detail || "تعیین سرپرست با خطا مواجه شد.");
    }
  }

  // سرپرست واحد را برمی‌دارد
  async function handleRemoveSupervisor() {
    try {
      await removeDepartmentSupervisor(department.id);
      onChanged();
    } catch (err) {
      onError(err.response?.data?.detail || "حذف سرپرست با خطا مواجه شد.");
    }
  }

  // فرد انتخاب‌شده را سرشیفت واحد می‌کند
  async function handleAddShiftLead(employee) {
    try {
      await addShiftLead(department.id, employee.id);
      onChanged();
    } catch (err) {
      onError(err.response?.data?.detail || "افزودن سرشیفت با خطا مواجه شد.");
    }
  }

  // سرشیفت را حذف می‌کند
  async function handleRemoveShiftLead(shiftLeadId) {
    try {
      await removeShiftLead(shiftLeadId);
      onChanged();
    } catch (err) {
      onError(err.response?.data?.detail || "حذف سرشیفت با خطا مواجه شد.");
    }
  }

  // پرسنل را به سرشیفت تخصیص می‌دهد؛ مقدار خالی تخصیص را حذف می‌کند
  async function handleAssignShift(employeeId, shiftLeadId) {
    try {
      if (shiftLeadId === "") {
        await removeShiftAssignment(employeeId);
      } else {
        await setShiftAssignment(employeeId, shiftLeadId);
      }
      onChanged();
    } catch (err) {
      onError(err.response?.data?.detail || "تخصیص سرشیفت با خطا مواجه شد.");
    }
  }

  return (
    <Accordion disableGutters variant="outlined">
      {/* خلاصه‌ی واحد: نام، سرپرست و تعداد سرشیفت‌ها */}
      <AccordionSummary expandIcon={<ExpandMoreOutlinedIcon />}>
        <Stack direction="row" spacing={1.5} alignItems="center">
          <Typography fontWeight={700}>{department.name}</Typography>
          {department.supervisor && (
            <Chip
              size="small"
              color="primary"
              icon={<SupervisorAccountOutlinedIcon />}
              label={`سرپرست: ${department.supervisor.first_name} ${department.supervisor.last_name}`}
            />
          )}
          {hasShiftLeads && <Chip size="small" label={`${department.shift_leads.length} سرشیفت`} />}
        </Stack>
      </AccordionSummary>
      <AccordionDetails>
        <Stack spacing={3}>
          {/* بخش سرپرست واحد */}
          <Box>
            <Typography variant="subtitle2" fontWeight={700} sx={{ mb: 1 }}>
              سرپرست واحد
            </Typography>
            {department.supervisor ? (
              <PersonChip employee={department.supervisor} onRemove={handleRemoveSupervisor} />
            ) : (
              <Typography variant="body2" color="text.secondary" sx={{ mb: 1 }}>
                هنوز سرپرستی برای این واحد تعیین نشده است.
              </Typography>
            )}
            <EmployeePicker
              siteId={siteId}
              label="تعیین/تغییر سرپرست (جست‌وجو در کل پرسنل سایت)"
              onSelect={handleSetSupervisor}
            />
          </Box>

          {/* پرسنل این واحد که به فهرست یک مدیر اضافه شده‌اند: از ارزیابی سرپرست/سرشیفت خارج‌اند */}
          {movedToManagers.length > 0 && (
            <Box>
              <Typography variant="subtitle2" fontWeight={700} sx={{ mb: 0.5 }}>
                زیر نظر مدیر (خارج از ارزیابی سرپرست این واحد)
              </Typography>
              <Typography variant="caption" color="text.secondary" sx={{ display: "block", mb: 1 }}>
                این افراد را فقط مدیرشان ارزیابی می‌کند؛ برای برگرداندن به سرپرست، از فهرست همان مدیر حذفشان کنید.
              </Typography>
              <Stack direction="row" flexWrap="wrap" useFlexGap spacing={0.5}>
                {movedToManagers.map(({ employee, managerName }) => (
                  <Chip
                    key={employee.id}
                    size="small"
                    variant="outlined"
                    label={`${employee.first_name} ${employee.last_name} ← ${managerName}`}
                  />
                ))}
              </Stack>
            </Box>
          )}

          {/* بخش سرشیفت‌ها: فهرست و افزودن از پرسنل همین واحد */}
          <Box>
            <Typography variant="subtitle2" fontWeight={700} sx={{ mb: 1 }}>
              سرشیفت‌های واحد (اختیاری)
            </Typography>
            <Typography variant="caption" color="text.secondary" sx={{ display: "block", mb: 1 }}>
              اگر حداقل یک سرشیفت اضافه کنید، سرپرست دیگر مستقیم پرسنل را ارزیابی نمی‌کند - فقط
              سرشیفت‌ها را ارزیابی می‌کند، و هر سرشیفت فقط زیرمجموعه اختصاصی خودش را.
            </Typography>
            <Stack direction="row" flexWrap="wrap" useFlexGap sx={{ mb: 1 }}>
              {department.shift_leads.map((sl) => (
                <PersonChip key={sl.id} employee={sl.employee} onRemove={() => handleRemoveShiftLead(sl.id)} />
              ))}
            </Stack>
            <EmployeePicker
              siteId={siteId}
              departmentIds={[department.id]}
              label="افزودن سرشیفت (از پرسنل همین واحد)"
              onSelect={handleAddShiftLead}
              excludeIds={assignedEmployeeIds}
            />
          </Box>

          {/* بخش تخصیص پرسنل به سرشیفت‌ها (فقط وقتی سرشیفت وجود دارد) */}
          {hasShiftLeads && (
            <Box>
              <Typography variant="subtitle2" fontWeight={700} sx={{ mb: 1 }}>
                تخصیص پرسنل به سرشیفت‌ها
              </Typography>
              <Typography variant="caption" color="text.secondary" sx={{ display: "block", mb: 1 }}>
                هر پرسنل باید زیرمجموعه دقیقاً یک سرشیفت باشد - پرسنلی که به هیچ سرشیفتی تخصیص داده
                نشود، توسط کسی ارزیابی نمی‌شود.
              </Typography>
              <DepartmentShiftAssignmentTable
                siteId={siteId}
                department={department}
                onAssign={handleAssignShift}
                managerOf={managerOf}
                refreshKey={refreshKey}
              />
            </Box>
          )}
        </Stack>
      </AccordionDetails>
    </Accordion>
  );
}

/**
 * صفحه‌ی اصلی ساختار ارزیابی: انتخاب سایت و نمایش مدیران و واحدهای آن.
 */
export default function EvaluationStructurePage() {
  const [sites, setSites] = useState([]);
  const [siteId, setSiteId] = useState("");
  const [structure, setStructure] = useState(null);  // ساختار ارزیابی سایت: { managers, departments }
  const [error, setError] = useState("");
  const [refreshKey, setRefreshKey] = useState(0);  // با هر بارگذاری ساختار عوض می‌شود تا انتخابگرها/جدول‌ها هم تازه شوند

  // دریافت سایت‌ها و انتخاب اولین سایت به‌صورت پیش‌فرض
  useEffect(() => {
    fetchSites().then((data) => {
      setSites(data);
      if (data.length > 0) setSiteId(data[0].id);
    });
  }, []);

  // ساختار ارزیابی سایت انتخاب‌شده را از سرور می‌گیرد (Ajax؛ بعد از هر افزودن/حذف هم صدا زده می‌شود و
  // کارت‌ها، شمارنده‌ها، انتخابگرها و جدول سرشیفت‌ها بدون رفرش صفحه به‌روز می‌شوند؛ Accordionهای باز بسته نمی‌شوند)
  const selectedSite = useRef(null);
  const request = useRef(0);
  function loadStructure() {
    if (!siteId || selectedSite.current !== siteId) return;
    const sequence = ++request.current;
    setError("");
    fetchEvaluationSiteStructure(siteId)
      .then((data) => {
        if (sequence !== request.current || selectedSite.current !== siteId) return;
        setStructure(data);
        setRefreshKey((k) => k + 1);
      })
      .catch((err) => setError(err.response?.data?.detail || "دریافت ساختار ارزیابی با خطا مواجه شد."));
  }

  // بارگذاری مجدد ساختار با تغییر سایت
  useEffect(() => {
    selectedSite.current = siteId;
    loadStructure();
    return () => { selectedSite.current = null; };
  }, [siteId]);

  // نگاشت «پرسنل ← نام مدیرش» از روی فهرست مدیران؛ برای نمایش «زیر نظر مدیر» در کارت واحدها
  const managerOf = useMemo(() => {
    const map = {};
    (structure?.managers || []).forEach((m) => {
      const name = m.title || `${m.employee.first_name} ${m.employee.last_name}`;
      m.assignments.forEach((a) => {
        map[a.target_employee.id] = name;
      });
    });
    return map;
  }, [structure]);

  // افراد هر واحد که زیر نظر یک مدیرند: { departmentId: [{ employee, managerName }] }
  const movedByDepartment = useMemo(() => {
    const map = {};
    (structure?.managers || []).forEach((m) => {
      const managerName = m.title || `${m.employee.first_name} ${m.employee.last_name}`;
      m.assignments.forEach((a) => {
        const depId = a.target_employee.department_id;
        if (depId == null) return;
        (map[depId] ||= []).push({ employee: a.target_employee, managerName });
      });
    });
    return map;
  }, [structure]);

  return (
    <Box>
      {/* سربرگ صفحه و توضیح کوتاه */}
      <Typography variant="h5" fontWeight={700} sx={{ mb: 1 }}>
        ساختار ارزیابی عملکرد
      </Typography>
      <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
        مشخص می‌کند چه کسی مجاز به ارزیابی چه کسی است - مستقل از نقش‌ها و مجوزهای عمومی سیستم؛ این
        انتساب‌ها مخصوص همین قابلیت ارزیابی هستند.
      </Typography>

      {/* راهنمای قوانین ارزیابی و مراحل شروع */}
      <Accordion variant="outlined" sx={{ mb: 3 }}>
        <AccordionSummary expandIcon={<ExpandMoreOutlinedIcon />}>
          <Stack direction="row" spacing={1} alignItems="center">
            <HelpOutlineOutlinedIcon fontSize="small" color="primary" />
            <Typography fontWeight={700}>راهنما - این صفحه چیکار می‌کنه؟</Typography>
          </Stack>
        </AccordionSummary>
        <AccordionDetails>
          <Typography variant="body2" sx={{ mb: 1.5 }}>
            این صفحه فقط یه چیز رو مشخص می‌کنه: <b>کی مجاز به ارزیابی‌کردن کیه</b>. سوال‌ها و فرم‌ها
            جای دیگه‌ای (صفحه «فرم‌های ارزیابی») ساخته می‌شن؛ اینجا فقط سلسله‌مراتب سازمانی رو مشخص
            می‌کنید.
          </Typography>
          <Typography variant="body2" fontWeight={700} sx={{ mb: 0.5 }}>
            قانون کلی:
          </Typography>
          <Stack component="ul" sx={{ pl: 2.5, m: 0, mb: 1.5 }} spacing={0.5}>
            <Typography component="li" variant="body2">
              <b>مدیر</b> (هر تعداد، هر عنوانی - مثلاً «مدیر سایت» یا «مدیر تولید») → دقیقاً همون
              افرادی رو ارزیابی می‌کنه که خودتون صریحاً به فهرستش اضافه کردید - هیچ قانون خودکاری
              وجود نداره. یعنی می‌تونید یه مدیر میانی هم تعریف کنید که فقط بخشی از سرپرست‌ها زیر
              نظرشن، و بقیه سرپرست‌ها مستقیم زیر یه مدیر دیگه (مثلاً مدیر سایت) باشن. همچنین می‌تونید
              هر فرد خاصی رو - حتی از یه واحد کاملاً متفاوت - مستقیم به فهرست هر مدیری اضافه کنید.
              ⚠️ هر فرد فقط می‌تونه هم‌زمان زیر یه مدیر باشه - اگه توی جست‌وجو کسی رو دیدید که غیرفعاله
              با نوشته «تحت ارزیابی فلانی»، یعنی از قبل به یه مدیر دیگه اضافه شده؛ باید اول از اونجا
              حذفش کنید.
            </Typography>
            <Typography component="li" variant="body2">
              <b>سرپرست واحد</b> → همه پرسنل واحدش رو ارزیابی می‌کنه (مگه این‌که برای اون واحد سرشیفت
              هم تعریف کرده باشید - اون‌وقت فقط سرشیفت‌ها رو ارزیابی می‌کنه).
            </Typography>
            <Typography component="li" variant="body2">
              <b>سرشیفت</b> (اختیاری) → فقط پرسنلی که به خودش تخصیص داده شده رو ارزیابی می‌کنه.
            </Typography>
            <Typography component="li" variant="body2">
              <b>هر نفر فقط یک ارزیاب داره.</b> کسی که به فهرست یه مدیر اضافه بشه، دیگه زیر سرپرست واحد یا
              سرشیفتش نیست و فقط همون مدیر ارزیابیش می‌کنه (مثلاً خودِ سرپرست واحدها معمولاً همین‌طوری زیر یه مدیر
              قرار می‌گیرن). اگه ارزیاب کسی وسط دوره عوض بشه، ارزیابی‌ای که ارزیاب قبلی شروع یا ثبت کرده حذف نمی‌شه.
            </Typography>
            <Typography component="li" variant="body2">
              تغییرات این صفحه بلافاصله روی دوره‌های باز اعمال می‌شه (ارزیاب قبلی دیگه اون فرد رو نمی‌بینه و ارزیاب
              جدید می‌بینه)، به‌جز دوره‌هایی که غیرفعال شدن یا ارزیابی‌های انجام‌نشده‌شون بسته شده.
            </Typography>
            <Typography component="li" variant="body2">
              پرسنل معاف و پرسنل غیرفعال یا قطع همکاری‌کرده در کاراوب ارزیابی نمی‌شن؛ غیرفعال بودن حساب پرتال یه نفر
              روی ارزیابی شدن او اثری نداره.
            </Typography>
          </Stack>
          <Typography variant="body2" fontWeight={700} sx={{ mb: 0.5 }}>
            چطور شروع کنم؟
          </Typography>
          <Stack component="ol" sx={{ pl: 2.5, m: 0 }} spacing={0.5}>
            <Typography component="li" variant="body2">
              یه سایت رو از منوی بالا انتخاب کنید.
            </Typography>
            <Typography component="li" variant="body2">
              برای هر واحد سازمانی که پایین صفحه لیست شده، روش کلیک کنید و یه سرپرست انتخاب کنید (از
              بین کل پرسنل سایت - لازم نیست حتماً عضو همون واحد باشه).
            </Typography>
            <Typography component="li" variant="body2">
              «افزودن مدیر جدید» رو بزنید (مثلاً «مدیر سایت»)، بعد توی فهرست همون مدیر، دقیقاً همون
              سرپرست‌ها/افرادی که باید ارزیابی کنه رو اضافه کنید. اگه چارتتون چندسطحیه، چند مدیر
              مختلف بسازید و سرپرست‌ها رو بینشون تقسیم کنید.
            </Typography>
            <Typography component="li" variant="body2">
              فقط اگه واقعاً نیاز دارید (مثلاً واحد بزرگه و چند شیفت داره)، سرشیفت هم اضافه کنید.
            </Typography>
          </Stack>
        </AccordionDetails>
      </Accordion>

      {/* انتخاب سایت */}
      <TextField
        select
        label="سایت"
        value={siteId}
        onChange={(e) => setSiteId(e.target.value)}
        sx={{ minWidth: 240, mb: 3 }}
      >
        {sites.map((site) => (
          <MenuItem key={site.id} value={site.id}>
            {site.name}
          </MenuItem>
        ))}
      </TextField>

      {error && (
        <Alert severity="error" sx={{ mb: 3 }}>
          {error}
        </Alert>
      )}

      {structure && structure.site_id === siteId && (
        <Stack spacing={3}>
          {/* بخش مدیران: کارت هر مدیر و فرم افزودن مدیر */}
          <Box>
            <Typography variant="subtitle1" fontWeight={700} sx={{ mb: 1 }}>
              مدیران
            </Typography>
            <Typography variant="caption" color="text.secondary" sx={{ display: "block", mb: 1 }}>
              هر مدیر دقیقاً همون افرادی رو ارزیابی می‌کنه که صریحاً به فهرستش اضافه شده - روی هر
              مدیر کلیک کنید تا فهرستش رو ببینید و ویرایش کنید.
            </Typography>
            <Stack spacing={0.5} sx={{ mb: 1.5 }}>
              {structure.managers.map((manager) => (
                <ManagerCard
                  key={manager.id}
                  siteId={siteId}
                  sites={sites}
                  manager={manager}
                  onChanged={loadStructure}
                  onError={setError}
                  refreshKey={refreshKey}
                />
              ))}
            </Stack>
            <AddManagerForm siteId={siteId} onAdded={loadStructure} onError={setError} />
          </Box>

          {/* بخش واحدهای سازمانی: کارت هر واحد */}
          <Box>
            <Typography variant="subtitle1" fontWeight={700} sx={{ mb: 1.5 }}>
              واحدهای سازمانی
            </Typography>
            <Stack spacing={1.5}>
              {structure.departments.map((department) => (
                <DepartmentCard
                  key={department.id}
                  siteId={siteId}
                  department={department}
                  onChanged={loadStructure}
                  onError={setError}
                  managerOf={managerOf}
                  movedToManagers={(movedByDepartment[department.id] || []).filter(
                    (m) => m.employee.id !== department.supervisor?.id,
                  )}
                  refreshKey={refreshKey}
                />
              ))}
            </Stack>
          </Box>

          {/* معاف از ارزیابی (Migration 110) */}
          <EvaluationExemptionsSection key={siteId} siteId={siteId}
            external={structure.managers.flatMap(m=>m.assignments.map(a=>a.target_employee))
              .filter(e=>e.site_id && e.site_id!==siteId)} onError={setError} />
        </Stack>
      )}
    </Box>
  );
}
