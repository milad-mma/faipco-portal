/**
 * صفحه انتصاب دسته‌جمعی نقش: یک نقش را هم‌زمان به همه پرسنل یک سایت
 * و/یا یک واحد سازمانی اختصاص می‌دهد و پیش از ثبت، تعداد پرسنل منطبق با فیلتر را نشان می‌دهد.
 */
import { useEffect, useState } from "react";
import {
  Alert,
  Box,
  Button,
  Card,
  CircularProgress,
  MenuItem,
  Stack,
  TextField,
  Typography,
} from "@mui/material";
import GroupAddOutlinedIcon from "@mui/icons-material/GroupAddOutlined";
import { fetchRoles, bulkAssignRole } from "../api/users";
import { fetchSites } from "../api/sites";
import { fetchDepartments } from "../api/departments";


// کامپوننت صفحه؛ ورودی ندارد. فرم انتخاب نقش/سایت/واحد و دکمه انتصاب را رندر می‌کند
export default function BulkRoleAssignmentPage() {
  const [roles, setRoles] = useState(null);  // فهرست نقش‌ها (بدون superadmin)؛ null = در حال بارگذاری
  const [sites, setSites] = useState(null);
  const [departments, setDepartments] = useState([]);  // واحدهای سایت انتخاب‌شده

  const [roleId, setRoleId] = useState("");
  const [siteId, setSiteId] = useState("");
  const [departmentId, setDepartmentId] = useState("");

  const [preview, setPreview] = useState(null);
  const [failed, setFailed] = useState(false);
  const [catalogFailed, setCatalogFailed] = useState(false);
  const [retry, setRetry] = useState(0);
  const [catalogRetry, setCatalogRetry] = useState(0);
  const [isAssigning, setIsAssigning] = useState(false);
  const [result, setResult] = useState(null);

  useEffect(() => {
    let active = true;
    setCatalogFailed(false);
    Promise.all([fetchRoles(), fetchSites()]).then(([rows, locations]) => {
      if (!active) return;
      setRoles(rows.filter(r => r.name !== "superadmin"));
      setSites(locations);
    }).catch(() => { if (active) setCatalogFailed(true); });
    return () => { active = false; };
  }, [catalogRetry]);

  function resetPreview() {
    setFailed(false);
    setResult(null);
    setPreview(null);
  }

  useEffect(() => {
    if (!siteId) return;
    let active = true;
    Promise.all([fetchDepartments(siteId), roleId
      ? bulkAssignRole({ roleId, siteId, departmentId }, true) : null])
      .then(([units, data]) => {
        if (!active) return;
        if (!Array.isArray(units) || units.some(d => d.site_id !== siteId)
            || (departmentId && !units.some(d => d.id === departmentId))) throw Error();
        setDepartments(units);
        if (!roleId) return;
        if (data?.role_id !== roleId || data.site_id !== siteId
            || data.department_id !== (departmentId || null) || !data.revision
            || !Number.isInteger(data.total) || data.total < 0) throw Error();
        setPreview(data);
      }).catch(() => { if (active) setFailed(true); });
    return () => { active = false; };
  }, [roleId, siteId, departmentId, retry]);

  const ready = !failed && preview?.role_id === roleId && preview.site_id === siteId
    && preview.department_id === (departmentId || null) && preview.total > 0;
  async function handleAssign() {
    if (isAssigning || !ready) return;
    setResult(null);
    setIsAssigning(true);
    try {
      const data = await bulkAssignRole({
        roleId,
        revision: preview.revision,
        siteId: siteId || undefined,
        departmentId: departmentId || undefined,
      });
      setResult({
        success: true,
        message: `${data.assigned_count} نفر تازه این نقش را گرفتند. ${data.already_had_count} نفر از قبل داشتند (نادیده گرفته شد). مجموع پرسنل مطابق فیلتر: ${data.total_matched} نفر.`,
      });
    } catch (err) {
      setPreview(null);
      setFailed(true);
      const detail = err.response?.data?.detail;
      setResult({ success: false, message: typeof detail === "string" ? detail : "انتصاب دسته‌جمعی با خطا مواجه شد." });
    } finally {
      setIsAssigning(false);
    }
  }

  return (
    <Box sx={{ maxWidth: 640, mx: "auto" }}>
      <Typography variant="h5" fontWeight={700} sx={{ mb: 0.5 }}>
        انتصاب دسته‌جمعی نقش
      </Typography>
      <Typography variant="body2" color="text.secondary" sx={{ mb: 3 }}>
        یک نقش (مثلاً «hr-manager») را هم‌زمان به همه پرسنل یک سایت یا یک واحد سازمانی خاص
        اختصاص می‌دهد — بدون نیاز به انتخاب یکی‌یکی. پرسنلی که هنوز هیچ‌وقت وارد پرتال نشده هم
        مشکلی ندارد؛ حساب کاربری‌شان همین‌جا خودکار ساخته می‌شود.
      </Typography>

      <Card variant="outlined" sx={{ p: 3, borderRadius: 3 }}>
        {catalogFailed ? <Alert severity="error" action={<Button onClick={() => setCatalogRetry(n => n + 1)}>تلاش دوباره</Button>}>
          دریافت نقش‌ها یا سایت‌ها ناموفق بود.</Alert> : roles === null || sites === null ? (
          <CircularProgress size={20} />
        ) : (
          <Stack spacing={2.5}>
            {/* انتخاب نقش */}
            <TextField select label="نقش" value={roleId} disabled={isAssigning} onChange={(e) => { resetPreview(); setRoleId(e.target.value); }}>
              {roles.map((r) => (
                <MenuItem key={r.id} value={r.id}>
                  {r.name} {r.description ? `— ${r.description}` : ""}
                </MenuItem>
              ))}
            </TextField>

            {/* انتخاب سایت برای تعیین محدودهٔ پیش‌نمایش */}
            <TextField select label="سایت" value={siteId} disabled={isAssigning} onChange={(e) => {
              resetPreview();
              setDepartments([]);
              setDepartmentId("");
              setSiteId(e.target.value);
            }}>
              <MenuItem value="">انتخاب سایت</MenuItem>
              {sites.map((s) => (
                <MenuItem key={s.id} value={s.id}>
                  {s.name}
                </MenuItem>
              ))}
            </TextField>

            {/* انتخاب واحد؛ فقط بعد از انتخاب سایت فعال می‌شود */}
            <TextField
              select
              label="واحد سازمانی (اختیاری)"
              value={departmentId}
              onChange={(e) => { resetPreview(); setDepartmentId(e.target.value); }}
              disabled={isAssigning || !siteId || departments.length === 0}
              helperText={!siteId ? "اول یک سایت انتخاب کنید" : ""}
            >
              <MenuItem value="">همه واحدها</MenuItem>
              {departments.map((d) => (
                <MenuItem key={d.id} value={d.id}>
                  {d.name}
                </MenuItem>
              ))}
            </TextField>

            {/* نمایش تعداد پرسنل منطبق با فیلتر فعلی */}
            {failed ? <Alert severity="error" action={<Button onClick={() => { resetPreview(); setRetry(n => n + 1); }}>تلاش دوباره</Button>}>
              پیش‌نمایش معتبر نیست. اطلاعات گروه را دوباره دریافت کنید.</Alert> : siteId && roleId && (
              <Alert severity="info">
                {!preview ? (
                  <CircularProgress size={14} />
                ) : (
                  <>این فیلتر الان روی <strong>{preview.total} نفر</strong> منطبق است.</>
                )}
              </Alert>
            )}

            {/* پیام نتیجه و دکمه ثبت انتصاب */}
            <Box>
              {result && (
                <Alert severity={result.success ? "success" : "error"} sx={{ mb: 2 }}>
                  {result.message}
                </Alert>
              )}
              <Button
                variant="contained"
                startIcon={isAssigning ? <CircularProgress size={18} color="inherit" /> : <GroupAddOutlinedIcon />}
                onClick={handleAssign}
                disabled={isAssigning || !ready}
              >
                {isAssigning ? "در حال انتصاب..." : "اختصاص نقش به این گروه"}
              </Button>
            </Box>
          </Stack>
        )}
      </Card>
    </Box>
  );
}
