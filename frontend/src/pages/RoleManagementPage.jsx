// صفحه‌ی مدیریت نقش‌ها و مجوزها.
// فهرست نقش‌ها را نشان می‌دهد و امکان ساخت، ویرایش و حذف نقش با انتخاب از مجوزهای موجود
// (درخت مجوزها گروه‌بندی‌شده بر اساس پیشوند) را فراهم می‌کند.
import { Fragment, useEffect, useMemo, useRef, useState } from "react";
import {
  Alert,
  Box,
  Button,
  Card,
  Checkbox,
  Chip,
  CircularProgress,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  FormControlLabel,
  IconButton,
  Stack,
  Switch,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
  TextField,
  Tooltip,
  Typography,
} from "@mui/material";
import AddOutlinedIcon from "@mui/icons-material/AddOutlined";
import EditOutlinedIcon from "@mui/icons-material/EditOutlined";
import DeleteOutlineOutlinedIcon from "@mui/icons-material/DeleteOutlineOutlined";
import LockOutlinedIcon from "@mui/icons-material/LockOutlined";
import ExpandMoreOutlinedIcon from "@mui/icons-material/ExpandMoreOutlined";
import ChevronLeftOutlinedIcon from "@mui/icons-material/ChevronLeftOutlined";
import {
  createRole,
  deleteRole,
  fetchPermissions,
  fetchRoleDetail,
  fetchRoles,
  updateRole,
} from "../api/users";
import { useAuth } from "../context/AuthContext";
import NoteDialog from "../components/NoteDialog";
import SearchField from "../components/SearchField";

const EMPTY_FORM = { name: "", description: "", permissionIds: [] };  // مقدار اولیه‌ی فرم نقش

// ورودی: کد مجوز؛ خروجی: true اگر مجوز سطح ادمین باشد (پایان با «.manage» یا شروع با «system.»،
// مثل sites.manage یا system.backup). فقط برای نمایش برچسب هشدار کنار مجوز استفاده می‌شود.
function isAdminLevelPermission(code) {
  return code.endsWith(".manage") || code.startsWith("system.");
}

// مجوزهایی که اثرشان به یک سایت محدود نمی‌شود و روی کل سیستم است، حتی اگر نقش فقط برای یک سایت
// داده شود؛ باید فقط به افراد مورد اعتماد داده شوند. مقدار = توضیح نمایش‌داده‌شده در Tooltip.
const SYSTEM_WIDE_PERMISSIONS = {
  "roles.manage": "تعریف نقش‌ها بین همه‌ی سایت‌ها مشترک است؛ تغییر آن روی دسترسی همه اثر دارد.",
  "system.settings": "تنظیمات کلی سامانه (برندینگ، ظاهر و ...) برای همه‌ی سایت‌ها یکی است.",
  "sync.manage": "فاصله‌ی همگام‌سازی خودکار برای همه‌ی سایت‌ها مشترک است.",
  "birthdays.messages": "متن‌ها و ساعت پیام تبریک تولد برای همه‌ی سایت‌ها یکی است.",
  "feedback.view_all": "انتقادات و پیشنهادات پرسنل همه‌ی سایت‌ها را نشان می‌دهد.",
  "system.mobile_app": "تنظیمات ورود/خروج خودکار و نسخه‌ی اپ اندروید برای همه‌ی سایت‌ها یکی است.",
  "system.login_security": "تنظیمات قفل ورود، کپچا و IPهای معاف برای همه‌ی سایت‌ها یکی است؛ گزارش تلاش‌های ناموفق همه را نشان می‌دهد.",
  "reports.turnover_categories": "دسته‌بندی علت‌های ترک کار بین همه‌ی سایت‌ها مشترک است؛ تغییر آن گزارش همه را عوض می‌کند.",
};

/**
 * کامپوننت پنل مدیریت نقش/مجوز؛ ورودی ندارد.
 * نقش‌های جدید را از ترکیب مجوزهای موجود در سیستم می‌سازد یا نقش‌های موجود را ویرایش/حذف می‌کند.
 * ساخت مجوز جدید در این صفحه ممکن نیست، چون هر مجوز باید در Backend با همان Code بررسی شود.
 */
export default function RoleManagementPage() {
  const { refetchUser } = useAuth();
  const [roles, setRoles] = useState(null);  // null = در حال بارگذاری
  const [permissions, setPermissions] = useState(null);  // همه‌ی مجوزهای موجود؛ null = در حال بارگذاری
  const [dialogOpen, setDialogOpen] = useState(false);
  const [editingRoleId, setEditingRoleId] = useState(null); // null = ساخت نقش جدید
  const [form, setForm] = useState(EMPTY_FORM);
  const [isSaving, setIsSaving] = useState(false);
  const [error, setError] = useState("");
  const [roleToDelete, setRoleToDelete] = useState(null);  // نقشی که دیالوگ تأیید حذفش باز است
  const [expandedGroups, setExpandedGroups] = useState({});  // وضعیت باز/بسته‌ی هر گروه مجوز؛ پیش‌فرض باز
  const [query, setQuery] = useState("");  // جست‌وجوی مجوز در جدول
  const [onlySelected, setOnlySelected] = useState(false);  // فقط مجوزهای انتخاب‌شده
  const [isDeleting, setIsDeleting] = useState(false);
  const [deleteError, setDeleteError] = useState("");

  const request = useRef(0);
  const listRequest = useRef(0);
  const [listError, setListError] = useState(false);
  const [loadError, setLoadError] = useState("");
  const [original, setOriginal] = useState(null);
  const [confirmClear, setConfirmClear] = useState(false);

  async function loadRoles() {
    const id = ++listRequest.current;
    setListError(false);
    try {
      const rows = await fetchRoles();
      if (id === listRequest.current) setRoles(rows);
    } catch {
      if (id === listRequest.current) setListError(true);
    }
  }

  useEffect(() => {
    loadRoles();
    return () => { request.current++; listRequest.current++; };
  }, []);

  // گروه‌بندی مجوزها بر اساس پیشوند قبل از نقطه (مثلاً "notices.view" → گروه "notices")؛
  // خروجی: آرایه‌ی [نام گروه، مجوزها] مرتب‌شده بر اساس نام گروه
  const groupedPermissions = useMemo(() => {
    if (!permissions) return [];
    const groups = {};
    for (const p of permissions) {
      const prefix = p.code.split(".")[0];
      if (!groups[prefix]) groups[prefix] = [];
      groups[prefix].push(p);
    }
    return Object.entries(groups).sort(([a], [b]) => a.localeCompare(b));
  }, [permissions]);

  // گروه‌های قابل نمایش بعد از جست‌وجو و فیلتر «فقط انتخاب‌شده‌ها» (تیک گروه فقط روی ردیف‌های نمایش‌داده‌شده اثر دارد)
  const visibleGroups = useMemo(() => {
    const q = query.trim().toLowerCase();
    return groupedPermissions
      .map(([group, items]) => [
        group,
        items.filter(
          (p) =>
            (!onlySelected || form.permissionIds.includes(p.id)) &&
            (!q || p.code.toLowerCase().includes(q) || (p.description || "").toLowerCase().includes(q)),
        ),
      ])
      .filter(([, items]) => items.length > 0);
  }, [groupedPermissions, query, onlySelected, form.permissionIds]);

  function closeEditor() {
    if (isSaving) return;
    request.current++;
    setDialogOpen(false);
    setConfirmClear(false);
  }

  async function openEditor(roleId) {
    const id = ++request.current;
    setQuery("");
    setOnlySelected(false);
    setEditingRoleId(roleId);
    setForm(EMPTY_FORM);
    setPermissions(null);
    setOriginal(null);
    setLoadError("");
    setError("");
    setDialogOpen(true);
    try {
      const [catalog, detail] = await Promise.all([
        fetchPermissions(), roleId === null ? null : fetchRoleDetail(roleId),
      ]);
      if (id !== request.current) return;
      if (!Array.isArray(catalog) || !catalog.length) throw Error();
      if (roleId !== null) {
        if (detail?.id !== roleId || !detail.revision || !Array.isArray(detail.permissions)
            || !detail.permissions.every(p => catalog.some(c => c.id === p.id))) throw Error();
        setOriginal(detail);
        setForm({ name: detail.name, description: detail.description || "",
          permissionIds: detail.permissions.map(p => p.id) });
      }
      setPermissions(catalog);
    } catch {
      if (id === request.current) setLoadError("دریافت کامل اطلاعات نقش و مجوزها ممکن نشد.");
    }
  }

  // یک مجوز را در فرم انتخاب یا لغو انتخاب می‌کند
  function togglePermission(permissionId) {
    setForm((prev) => ({
      ...prev,
      permissionIds: prev.permissionIds.includes(permissionId)
        ? prev.permissionIds.filter((id) => id !== permissionId)
        : [...prev.permissionIds, permissionId],
    }));
  }

  // انتخاب/لغو انتخاب یک‌جای کل یک گروه؛ اگر همه‌ی مجوزهای گروه انتخاب‌شده باشند همه را لغو، وگرنه همه را انتخاب می‌کند
  function toggleGroup(items) {
    const ids = items.map((p) => p.id);
    const allSelected = ids.every((id) => form.permissionIds.includes(id));
    setForm((prev) => ({
      ...prev,
      permissionIds: allSelected
        ? prev.permissionIds.filter((id) => !ids.includes(id))
        : [...new Set([...prev.permissionIds, ...ids])],
    }));
  }

  // باز/بسته‌کردن یک گروه در درخت مجوزها
  function toggleGroupExpanded(group) {
    setExpandedGroups((prev) => ({ ...prev, [group]: !prev[group] }));
  }

  const ready = permissions !== null && !loadError && (editingRoleId === null || original?.id === editingRoleId);
  const canSave = ready && form.name.trim().length > 0 && !isSaving;

  // نقش را (ساخت یا ویرایش) ذخیره می‌کند، فهرست را بازخوانی و اطلاعات کاربر جاری را تازه می‌کند
  async function handleSave(confirmed = false) {
    if (!canSave) return;
    const clearing = original?.permissions.length > 0 && !form.permissionIds.length;
    if (clearing && !confirmed) {
      setConfirmClear(true);
      return;
    }
    setConfirmClear(false);
    setError("");
    setIsSaving(true);
    const payload = {
      name: form.name.trim(),
      description: form.description.trim() || null,
      permission_ids: form.permissionIds,
    };
    try {
      if (editingRoleId) {
        await updateRole(editingRoleId, { ...payload, revision: original.revision, confirm_clear: clearing });
      } else {
        await createRole(payload);
      }
      setDialogOpen(false);
      loadRoles();
      // فلگ‌های can_* کاربر جاری دوباره خوانده می‌شوند تا اگر نقش خودش تغییر کرده، منوها بی‌درنگ به‌روز شوند
      refetchUser().catch(() => {});
    } catch (err) {
      if (err.response?.status === 409) {
        setLoadError("این نقش تغییر کرده است. اطلاعات جدید را دریافت و تغییرات خود را دوباره بررسی کنید.");
      } else {
        const detail = err.response?.data?.detail;
        setError(typeof detail === "string" ? detail : "ذخیره نقش با خطا مواجه شد.");
      }
    } finally {
      setIsSaving(false);
    }
  }

  // نقش انتخاب‌شده را حذف و از فهرست برمی‌دارد؛ خطای سرور در دیالوگ نمایش داده می‌شود
  async function handleConfirmDelete() {
    if (!roleToDelete) return;
    setDeleteError("");
    setIsDeleting(true);
    try {
      await deleteRole(roleToDelete.id);
      setRoles((prev) => prev.filter((r) => r.id !== roleToDelete.id));
      setRoleToDelete(null);
    } catch (err) {
      setDeleteError(err.response?.data?.detail || "حذف نقش با خطا مواجه شد.");
    } finally {
      setIsDeleting(false);
    }
  }

  return (
    <Box>
      <Stack direction="row" justifyContent="space-between" alignItems="center" sx={{ mb: 3 }}>
        <Typography variant="h5" fontWeight={700}>
          مدیریت نقش/مجوز
        </Typography>
        <Button variant="contained" startIcon={<AddOutlinedIcon />} onClick={() => openEditor(null)}>
          نقش جدید
        </Button>
      </Stack>

      {/* فهرست کارت‌های نقش (یا نشانگر بارگذاری) */}
      {listError ? (
        <Alert severity="error" action={<Button onClick={loadRoles}>تلاش دوباره</Button>}>دریافت نقش‌ها ناموفق بود.</Alert>
      ) : roles === null ? (
        <Box sx={{ display: "flex", justifyContent: "center", py: 6 }}>
          <CircularProgress />
        </Box>
      ) : (
        <Stack spacing={1.5}>
          {roles.map((role) => (
            <Card key={role.id} variant="outlined" sx={{ borderRadius: 2, p: 2 }}>
              <Stack direction="row" justifyContent="space-between" alignItems="center">
                <Box sx={{ minWidth: 0 }}>
                  <Stack direction="row" spacing={1} alignItems="center">
                    <Typography variant="body1" fontWeight={700}>
                      {role.name}
                    </Typography>
                    {/* برچسب نقش: superadmin کاملاً غیرقابل‌تغییر است (نامش در کد بررسی می‌شود)؛
                        is_system فقط نشان می‌دهد نقش پیش‌فرضِ نصب است و مانع ویرایش/حذف نیست */}
                    {role.name === "superadmin" ? (
                      <Chip
                        size="small"
                        icon={<LockOutlinedIcon fontSize="small" />}
                        label="سیستمی — کاملاً غیرقابل‌تغییر"
                        variant="outlined"
                      />
                    ) : (
                      role.is_system && <Chip size="small" label="پیش‌فرض" variant="outlined" />
                    )}
                  </Stack>
                  {role.description && (
                    <Typography variant="body2" color="text.secondary">
                      {role.description}
                    </Typography>
                  )}
                </Box>
                {/* دکمه‌های ویرایش و حذف (برای superadmin نمایش داده نمی‌شوند) */}
                <Stack direction="row" sx={{ flexShrink: 0 }}>
                  {role.name !== "superadmin" && (
                    <IconButton size="small" onClick={() => openEditor(role.id)} aria-label="ویرایش">
                      <EditOutlinedIcon fontSize="small" />
                    </IconButton>
                  )}
                  {role.name !== "superadmin" && (
                    <IconButton
                      size="small"
                      color="error"
                      onClick={() => {
                        setDeleteError("");
                        setRoleToDelete(role);
                      }}
                      aria-label="حذف"
                    >
                      <DeleteOutlineOutlinedIcon fontSize="small" />
                    </IconButton>
                  )}
                </Stack>
              </Stack>
            </Card>
          ))}
        </Stack>
      )}

      {/* Dialog ساخت/ویرایش نقش */}
      <Dialog open={dialogOpen} onClose={closeEditor} maxWidth="md" fullWidth>
        <DialogTitle>{editingRoleId ? "ویرایش نقش" : "نقش جدید"}</DialogTitle>
        <DialogContent>
          {loadError ? (
            <Alert severity="error" action={<Button onClick={() => openEditor(editingRoleId)}>دریافت دوباره</Button>}>{loadError}</Alert>
          ) : !ready ? <CircularProgress size={24} aria-label="دریافت مجوزها" /> : (
          <Stack spacing={2} sx={{ mt: 1 }} inert={isSaving ? "" : undefined}>
            <TextField
              label="نام نقش"
              value={form.name}
              onChange={(e) => setForm((prev) => ({ ...prev, name: e.target.value }))}
              fullWidth
              autoFocus
            />
            <TextField
              label="توضیح (اختیاری)"
              value={form.description}
              onChange={(e) => setForm((prev) => ({ ...prev, description: e.target.value }))}
              fullWidth
              multiline
              minRows={2}
            />
            <Box>
              {/* درخت مجوزها: هر گروه یک گره والد با چک‌باکس کل گروه و فرزندان قابل باز/بسته‌شدن */}
              <Typography variant="subtitle2" fontWeight={700} sx={{ mb: 1 }}>
                مجوزهای این نقش
              </Typography>
              {/* راهنمای برچسب مجوزهای حساس */}
              <Alert severity="warning" sx={{ mb: 1 }}>
                مجوزهای «کل سیستم» حتی اگر نقش فقط برای یک سایت داده شود روی همه‌ی سایت‌ها اثر دارند؛ آن‌ها را فقط به
                افراد مورد اعتماد بدهید.
              </Alert>
              {permissions === null ? (
                <CircularProgress size={20} />
              ) : (
                <>
                  <Stack direction="row" spacing={1} alignItems="center" flexWrap="wrap" useFlexGap sx={{ mb: 1 }}>
                    <SearchField
                      value={query}
                      onChange={setQuery}
                      placeholder="جست‌وجوی مجوز…"
                      fullWidth={false}
                      sx={{ flex: 1, minWidth: 160 }}
                    />
                    <FormControlLabel
                      control={
                        <Switch size="small" checked={onlySelected} onChange={(e) => setOnlySelected(e.target.checked)} />
                      }
                      label={<Typography variant="body2">فقط انتخاب‌شده‌ها ({form.permissionIds.length})</Typography>}
                    />
                  </Stack>
                  {/* جدول درختی مجوزها (مثل تب «مجوزهای مستقیم» پرسنل): ردیف گروه با تیک کل گروه و باز/بسته، زیرش مجوزها.
                      مجوز نقش سایت ندارد (سایت موقع دادن نقش به هر نفر انتخاب می‌شود) پس فقط یک ستون تیک دارد. */}
                  {visibleGroups.length === 0 ? (
                    <Typography variant="body2" color="text.secondary" sx={{ py: 2, textAlign: "center" }}>
                      {onlySelected ? "هنوز مجوزی انتخاب نشده." : "مجوزی پیدا نشد."}
                    </Typography>
                  ) : (
                    <TableContainer sx={{ maxHeight: 420, border: 1, borderColor: "divider", borderRadius: 1.5 }}>
                      <Table size="small" stickyHeader>
                        <TableHead>
                          <TableRow>
                            <TableCell sx={{ fontWeight: 700 }}>مجوز</TableCell>
                            <TableCell align="center" sx={{ fontWeight: 700, width: 90 }}>
                              دسترسی
                            </TableCell>
                          </TableRow>
                        </TableHead>
                        <TableBody>
                          {visibleGroups.map(([group, items]) => {
                            const selectedCount = items.filter((p) => form.permissionIds.includes(p.id)).length;
                            const allSelected = selectedCount === items.length;
                            const isExpanded = expandedGroups[group] !== false;
                            return (
                              <Fragment key={group}>
                                {/* ردیف گروه — یک شاخه از درخت مجوزها (مثلاً «vehicles») */}
                                <TableRow sx={{ bgcolor: "action.selected" }}>
                                  <TableCell sx={{ cursor: "pointer" }} onClick={() => toggleGroupExpanded(group)}>
                                    <Stack direction="row" alignItems="center" spacing={0.5}>
                                      <IconButton size="small" sx={{ p: 0.25 }}>
                                        {isExpanded ? (
                                          <ExpandMoreOutlinedIcon fontSize="small" />
                                        ) : (
                                          <ChevronLeftOutlinedIcon fontSize="small" />
                                        )}
                                      </IconButton>
                                      <Typography variant="body2" fontWeight={700} sx={{ flex: 1 }}>
                                        {group}
                                      </Typography>
                                      <Typography variant="caption" color="text.secondary">
                                        {selectedCount}/{items.length}
                                      </Typography>
                                    </Stack>
                                  </TableCell>
                                  <TableCell align="center" sx={{ py: 0 }}>
                                    <Tooltip title={`همه‌ی مجوزهای گروه ${group}`} arrow>
                                      <Checkbox
                                        size="small"
                                        checked={allSelected}
                                        indeterminate={selectedCount > 0 && !allSelected}
                                        onChange={() => toggleGroup(items)}
                                      />
                                    </Tooltip>
                                  </TableCell>
                                </TableRow>
                                {/* ردیف‌های فرزند — تک‌تک مجوزهای همین شاخه */}
                                {isExpanded &&
                                  items.map((p) => (
                                    <TableRow key={p.id} hover>
                                      <TableCell sx={{ pl: 4 }}>
                                        <Stack direction="row" spacing={0.75} alignItems="center" flexWrap="wrap" useFlexGap>
                                          <Typography variant="body2">{p.code}</Typography>
                                          {SYSTEM_WIDE_PERMISSIONS[p.code] && (
                                            <Tooltip title={SYSTEM_WIDE_PERMISSIONS[p.code]} arrow>
                                              <Chip
                                                size="small"
                                                color="error"
                                                label="کل سیستم — فقط افراد مورد اعتماد"
                                                sx={{ height: 18, fontSize: 10 }}
                                              />
                                            </Tooltip>
                                          )}
                                          {isAdminLevelPermission(p.code) && (
                                            <Chip
                                              size="small"
                                              color="warning"
                                              variant="outlined"
                                              label="دسترسی ادمین"
                                              sx={{ height: 18, fontSize: 10 }}
                                            />
                                          )}
                                        </Stack>
                                        {p.description && (
                                          <Typography variant="caption" color="text.secondary" display="block">
                                            {p.description}
                                          </Typography>
                                        )}
                                      </TableCell>
                                      <TableCell align="center" sx={{ py: 0 }}>
                                        <Checkbox
                                          size="small"
                                          checked={form.permissionIds.includes(p.id)}
                                          onChange={() => togglePermission(p.id)}
                                          inputProps={{ "aria-label": p.code }}
                                        />
                                      </TableCell>
                                    </TableRow>
                                  ))}
                              </Fragment>
                            );
                          })}
                        </TableBody>
                      </Table>
                    </TableContainer>
                  )}
                </>
              )}
            </Box>
            {error && <Alert severity="error">{error}</Alert>}
          </Stack>)}
        </DialogContent>
        <DialogActions sx={{ p: 2.5 }}>
          <Button disabled={isSaving} onClick={closeEditor}>انصراف</Button>
          <Button variant="contained" disabled={!canSave} onClick={() => handleSave()}>
            {isSaving ? "در حال ذخیره..." : "ذخیره"}
          </Button>
        </DialogActions>
      </Dialog>

      <NoteDialog open={confirmClear} hideNote title="حذف همهٔ مجوزهای نقش"
        warning={`همهٔ مجوزهای نقش «${original?.name || ""}» حذف می‌شوند. این تغییر بر تمام دارندگان این نقش اثر می‌گذارد.`}
        confirmLabel="حذف همهٔ مجوزها" onClose={() => setConfirmClear(false)}
        onConfirm={() => handleSave(true)} />

      {/* Dialog تأیید حذف */}
      <Dialog open={Boolean(roleToDelete)} onClose={() => setRoleToDelete(null)} maxWidth="xs" fullWidth>
        <DialogTitle>حذف نقش</DialogTitle>
        <DialogContent>
          <Typography variant="body2" sx={{ mb: deleteError ? 2 : 0 }}>
            آیا از حذف نقش «{roleToDelete?.name}» مطمئن هستید؟ این عمل قابل‌بازگشت نیست.
          </Typography>
          {deleteError && <Alert severity="error">{deleteError}</Alert>}
        </DialogContent>
        <DialogActions sx={{ p: 2.5 }}>
          <Button onClick={() => setRoleToDelete(null)}>انصراف</Button>
          <Button variant="contained" color="error" disabled={isDeleting} onClick={handleConfirmDelete}>
            حذف
          </Button>
        </DialogActions>
      </Dialog>
    </Box>
  );
}
