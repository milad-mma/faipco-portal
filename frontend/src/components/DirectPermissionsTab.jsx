/** مجوز مستقیم، انتخاب سایت‌های فعلی و اعطای صریح سراسری توسط مدیر ارشد. */
import { useAuth } from "../context/AuthContext";
import { Fragment, useEffect, useMemo, useState } from "react";
import {
  Alert,
  Box,
  Button,
  Checkbox,
  CircularProgress,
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
  Tooltip,
  Typography,
} from "@mui/material";
import ExpandMoreOutlinedIcon from "@mui/icons-material/ExpandMoreOutlined";
import ChevronLeftOutlinedIcon from "@mui/icons-material/ChevronLeftOutlined";
import SearchField from "./SearchField";
import {
  fetchEmployeePermissions,
  replaceEmployeePermissions,
} from "../api/employees";
import { fetchPermissions } from "../api/users";
import { roleDisplayName } from "../utils/roleLabels";

const ALL = "future";
const CURRENT = "current";

// آیا مجوز مستقیم (null = همه، آرایه = سایت‌ها، undefined = ندارد) شامل این ستون است؟
function covers(grant, column, siteIds) {
  if (grant === undefined) return false;
  if (column === ALL) return grant === null;
  if (column === CURRENT) return siteIds.length > 0 && (grant === null || siteIds.every(id => grant.includes(id)));
  return grant === null || grant.includes(column);
}

// وضعیت جدید یک مجوز بعد از تیک/برداشتن یک ستون. siteIds = همه‌ی سایت‌های ستون‌دار (برای شکستن «همه»)
function applyColumn(grant, column, on, siteIds) {
  if (column === ALL) return on ? null : (siteIds.length ? [...siteIds] : undefined);
  if (column === CURRENT) return grant === null ? null : (on ? [...siteIds] : undefined);
  if (on) {
    if (grant === null) return null;
    const list = [...(grant || [])];
    if (!list.includes(column)) list.push(column);
    return list;
  }
  const base = grant === null ? siteIds : grant || [];
  const list = base.filter((id) => id !== column);
  return list.length ? list : undefined;
}

export default function DirectPermissionsTab({ employee, sites, allSites }) {
  const { user } = useAuth();
  const canGrantFuture = user?.is_superuser === true;
  const [permissions, setPermissions] = useState(null); // همه‌ی مجوزهای سیستم
  const [inherited, setInherited] = useState([]); // از نقش‌ها: {code, role_name, site_id}
  const [allowedSiteIds, setAllowedSiteIds] = useState(null); // سایت‌های users.manage بیننده؛ null = نامحدود
  const [grants, setGrants] = useState({}); // وضعیت ویرایش: {permission_id: null | [site_id]}
  const [saved, setSaved] = useState({}); // آخرین وضعیت ذخیره‌شده (برای تشخیص تغییر)
  const [expanded, setExpanded] = useState({});
  const [onlyDirect, setOnlyDirect] = useState(false);
  const [query, setQuery] = useState("");
  const [error, setError] = useState("");
  const [success, setSuccess] = useState("");
  const [revision, setRevision] = useState(null);
  const [retry, setRetry] = useState(0);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    if (!employee) return;
    let ignore = false;
    setRevision(null);
    setPermissions(null);
    setError("");
    setSuccess("");
    Promise.all([fetchPermissions(), fetchEmployeePermissions(employee.id)])
      .then(([perms, mine]) => {
        if (ignore) return;
        if (mine?.employee_id !== employee.id || mine.employee_site_id !== employee.site_id || !mine.revision || !Array.isArray(mine.direct)
            || !Array.isArray(mine.inherited) || !Array.isArray(perms) || !perms.length
            || !(mine.allowed_site_ids === null || Array.isArray(mine.allowed_site_ids))
            || !mine.direct.every(d => perms.some(p => p.id === d.permission_id)
              && (d.site_ids === null || Array.isArray(d.site_ids)))) throw Error();
        setRevision(mine.revision);
        setPermissions(perms);
        setInherited(mine.inherited || []);
        setAllowedSiteIds(mine.allowed_site_ids ?? null);
        const state = {};
        for (const d of mine.direct || [])
          state[d.permission_id] = d.site_ids === null ? null : [...d.site_ids];
        setGrants(state);
        setSaved(state);
      })
      .catch(
        (err) =>
          !ignore &&
          setError(err.response?.data?.detail || "دریافت مجوزها ناموفق بود."),
      );
    return () => {
      ignore = true;
    };
  }, [employee.id, employee.site_id, retry]);

  // گروه‌بندی با پیشوند کد (مثل صفحه‌ی نقش‌ها) + فیلتر جست‌وجو و «فقط مستقیم»
  const grouped = useMemo(() => {
    if (!permissions) return [];
    const q = query.trim().toLowerCase();
    const groups = {};
    for (const p of permissions) {
      if (onlyDirect && !(p.id in grants)) continue;
      if (
        q &&
        !p.code.toLowerCase().includes(q) &&
        !(p.description || "").toLowerCase().includes(q)
      )
        continue;
      const prefix = p.code.split(".")[0];
      (groups[prefix] ||= []).push(p);
    }
    return Object.entries(groups).sort(([a], [b]) => a.localeCompare(b));
  }, [permissions, grants, onlyDirect, query]);

  // مجوزهای ارث‌رسیده از نقش‌ها: {code: [{role_name, site_id}]}
  const inheritedByCode = useMemo(() => {
    const map = {};
    for (const i of inherited) (map[i.code] ||= []).push(i);
    return map;
  }, [inherited]);

  const unrestricted = allowedSiteIds === null;
  // ردیفی که بیننده اجازه‌ی تغییرش را ندارد (سراسری یا سایت خارج از اختیار): فقط نمایش
  const isLocked = (scope) =>
    scope === null ? !canGrantFuture : scope.some(id => !siteIds.includes(id));

  const dirty = useMemo(
    () =>
      JSON.stringify(sortGrants(grants)) !== JSON.stringify(sortGrants(saved)),
    [grants, saved],
  );
  const siteName = (id) =>
    (allSites || sites).find((s) => s.id === id)?.name || "—";

  const siteIds = sites.map(s => s.id).filter(id => unrestricted || allowedSiteIds.includes(id));
  const columns = [...(siteIds.length > 1 ? [CURRENT] : []), ...(canGrantFuture ? [ALL] : []), ...siteIds];

  // خانه‌ی (مجوز، ستون) قابل تغییر است؟ ردیف قفل (خارج از اختیار بیننده) نه
  const editable = (p, column) => (column !== ALL || canGrantFuture)
    && !(column === CURRENT && grants[p.id] === null)
    && (!(p.id in grants) || !isLocked(grants[p.id]));

  function toggleCell(p, column) {
    if (!editable(p, column)) return;
    setGrants((prev) => {
      const next = { ...prev };
      const value = applyColumn(prev[p.id], column, !covers(prev[p.id], column, siteIds), siteIds);
      if (value === undefined) delete next[p.id];
      else next[p.id] = value;
      return next;
    });
  }

  // تیک ستون در ردیف گروه: همه‌ی مجوزهای قابل‌تغییر گروه برای این ستون روشن/خاموش
  function toggleGroupColumn(items, column) {
    setGrants((prev) => {
      const targets = items.filter(p => editable(p, column));
      const allOn = targets.length > 0 && targets.every((p) => covers(prev[p.id], column, siteIds));
      const next = { ...prev };
      for (const p of targets) {
        const value = applyColumn(prev[p.id], column, !allOn, siteIds);
        if (value === undefined) delete next[p.id];
        else next[p.id] = value;
      }
      return next;
    });
  }

  // نقش‌هایی که این مجوز را برای این ستون می‌دهند (نقش سراسری همه‌ی ستون‌ها را پوشش می‌دهد)
  function rolesFor(code, column) {
    return (inheritedByCode[code] || []).filter(
      (r) => r.site_id == null || (column !== ALL && r.site_id === column),
    );
  }

  async function handleSave() {
    if (!revision || saving || !dirty) return;
    setSaving(true);
    setError("");
    setSuccess("");
    try {
      const payload = Object.entries(grants).map(([id, siteIds]) => ({
        permission_id: Number(id),
        site_ids: siteIds,
        ...(siteIds === null && canGrantFuture ? { include_future_sites: true } : {}),
      }));
      const result = await replaceEmployeePermissions(employee.id, payload, revision);
      if (result?.employee_id !== employee.id || !result.revision || !Array.isArray(result.direct)) throw Error();
      setRevision(result.revision);
      setAllowedSiteIds(result.allowed_site_ids);
      const state = {};
      for (const d of result.direct || [])
        state[d.permission_id] = d.site_ids === null ? null : [...d.site_ids];
      setGrants(state);
      setSaved(state);
      setInherited(result.inherited || []);
      setSuccess("مجوزهای مستقیم ذخیره شد.");
    } catch (err) {
      if (err.response?.status === 409) setRevision(null);
      const detail = err.response?.data?.detail;
      setError(typeof detail === "string" ? detail : "ذخیره‌ی مجوزها ناموفق بود.");
    } finally {
      setSaving(false);
    }
  }

  if (!revision && error) return (
    <Alert severity="error" action={<Button onClick={() => setRetry(n => n + 1)}>دریافت دوباره</Button>}>{error}</Alert>
  );
  if (!revision || permissions === null) {
    return (
      <Box sx={{ py: 3, textAlign: "center" }}>
        <CircularProgress size={22} />
      </Box>
    );
  }

  const directCount = Object.keys(grants).length;
  const columnLabel = column => column === ALL ? "همهٔ سایت‌های فعلی و آینده"
    : column === CURRENT ? "همهٔ سایت‌های فعلی" : siteName(column);
  const stickyCell = {
    position: "sticky",
    right: 0,
    bgcolor: "background.paper",
    zIndex: 1,
    minWidth: 220,
    maxWidth: 320,
  };

  return (
    <Stack spacing={1.5}>
      <Alert severity="info" sx={{ py: 0.5 }}>
        انتخاب همهٔ سایت‌های فعلی فقط شامل سایت‌های قابل انتخاب امروز است.
        {canGrantFuture
          ? " برای دسترسی خودکار به سایت‌های جدید، ستون «همهٔ سایت‌های فعلی و آینده» را تیک بزنید. با برداشتن آن، دسترسی به سایت‌های فعلی باقی می‌ماند."
          : " فقط مدیر ارشد می‌تواند دسترسی به سایت‌های آینده بدهد."}
        خانه‌های خاکستری مربوط به نقش از اینجا قابل تغییر نیستند.
      </Alert>
      <Stack
        direction="row"
        spacing={1}
        alignItems="center"
        flexWrap="wrap"
        useFlexGap
      >
        {/* فیلتر سمت کلاینت (فهرست کوچک است) */}
        <SearchField
          value={query}
          onChange={setQuery}
          placeholder="جست‌وجوی مجوز…"
          fullWidth={false}
          sx={{ flex: 1, minWidth: 160 }}
        />
        <FormControlLabel
          control={
            <Switch
              size="small"
              checked={onlyDirect}
              onChange={(e) => setOnlyDirect(e.target.checked)}
            />
          }
          label={
            <Typography variant="body2">
              فقط مستقیم‌ها ({directCount})
            </Typography>
          }
        />
      </Stack>
      {error && <Alert severity="error">{error}</Alert>}
      {success && <Alert severity="success">{success}</Alert>}

      {grouped.length === 0 ? (
        <Typography
          variant="body2"
          color="text.secondary"
          sx={{ py: 2, textAlign: "center" }}
        >
          {onlyDirect ? "هنوز مجوز مستقیمی داده نشده." : "مجوزی پیدا نشد."}
        </Typography>
      ) : (
        <TableContainer
          sx={{ maxHeight: 440, border: 1, borderColor: "divider", borderRadius: 1.5 }}
        >
          <Table size="small" stickyHeader>
            <TableHead>
              <TableRow>
                <TableCell sx={{ ...stickyCell, zIndex: 3, fontWeight: 700 }}>
                  مجوز
                </TableCell>
                {columns.map((column) => (
                  <TableCell
                    key={column}
                    align="center"
                    sx={{
                      fontWeight: 700,
                      whiteSpace: "nowrap",
                      bgcolor: column === ALL ? "action.hover" : undefined,
                    }}
                  >
                    {columnLabel(column)}
                  </TableCell>
                ))}
              </TableRow>
            </TableHead>
            <TableBody>
              {grouped.map(([group, items]) => {
                const isExpanded = expanded[group] !== false;
                const selectedCount = items.filter((p) => p.id in grants).length;

                return (
                  <Fragment key={group}>
                    {/* ردیف گروه (درخت): باز/بسته + تیک «همه‌ی مجوزهای گروه» برای هر ستون */}
                    <TableRow sx={{ bgcolor: "action.selected" }}>
                      <TableCell
                        sx={{ ...stickyCell, bgcolor: "action.selected", cursor: "pointer" }}
                        onClick={() =>
                          setExpanded((prev) => ({ ...prev, [group]: !isExpanded }))
                        }
                      >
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
                      {columns.map((column) => {
                        const targets = items.filter(p => editable(p, column));
                        const on = targets.filter((p) => covers(grants[p.id], column, siteIds)).length;
                        return (
                          <TableCell key={column} align="center" sx={{ py: 0 }}>
                            <Tooltip
                              title={`همه‌ی مجوزهای گروه ${group} — ${columnLabel(column)}`}
                              arrow
                            >
                              <span>
                                <Checkbox
                                  size="small"
                                  disabled={saving || targets.length === 0}
                                  checked={targets.length > 0 && on === targets.length}
                                  indeterminate={on > 0 && on < targets.length}
                                  onChange={() => toggleGroupColumn(items, column)}
                                />
                              </span>
                            </Tooltip>
                          </TableCell>
                        );
                      })}
                    </TableRow>
                    {isExpanded &&
                      items.map((p) => {
                        const grant = grants[p.id];
                        const locked = p.id in grants && isLocked(grant);
                        return (
                          <TableRow key={p.id} hover>
                            <TableCell sx={{ ...stickyCell, pl: 4 }}>
                              <Typography variant="body2">{p.code}</Typography>
                              {p.description && (
                                <Typography
                                  variant="caption"
                                  color="text.secondary"
                                  display="block"
                                >
                                  {p.description}
                                </Typography>
                              )}
                              {locked && (
                                <Typography variant="caption" color="warning.main" display="block">
                                  {grant === null ? "همهٔ سایت‌های فعلی و آینده — فقط خواندنی" : "شامل سایت خارج از اختیار شما — فقط خواندنی"}
                                </Typography>
                              )}
                            </TableCell>
                            {columns.map((column) => {
                              const direct = covers(grant, column, siteIds);
                              const roles = direct ? [] : rolesFor(p.code, column);
                              if (roles.length > 0) {
                                return (
                                  <TableCell key={column} align="center" sx={{ py: 0 }}>
                                    <Tooltip
                                      title={`از نقش ${roles.map((r) => roleDisplayName(r.role_name)).join("، ")}`}
                                      arrow
                                    >
                                      <span>
                                        <Checkbox size="small" checked disabled />
                                      </span>
                                    </Tooltip>
                                  </TableCell>
                                );
                              }
                              return (
                                <TableCell
                                  key={column}
                                  align="center"
                                  sx={{ py: 0, bgcolor: column === ALL ? "action.hover" : undefined }}
                                >
                                  <Checkbox
                                    size="small"
                                    checked={direct}
                                    disabled={saving || !editable(p, column)}
                                    onChange={() => toggleCell(p, column)}
                                    inputProps={{ "aria-label": `${p.code} — ${columnLabel(column)}` }}
                                  />
                                </TableCell>
                              );
                            })}
                          </TableRow>
                        );
                      })}
                  </Fragment>
                );
              })}
            </TableBody>
          </Table>
        </TableContainer>
      )}

      <Stack direction="row" spacing={1} alignItems="center">
        <Button
          variant="contained"
          size="small"
          onClick={handleSave}
          disabled={!dirty || saving}
        >
          {saving ? "در حال ذخیره..." : "ذخیره‌ی مجوزهای مستقیم"}
        </Button>
        {dirty && (
          <Button
            size="small"
            onClick={() => setGrants(saved)}
            disabled={saving}
          >
            انصراف از تغییرات
          </Button>
        )}
      </Stack>
    </Stack>
  );
}

// برای مقایسه‌ی دو وضعیت: کلیدها و سایت‌ها مرتب می‌شوند
function sortGrants(obj) {
  return Object.keys(obj)
    .sort((a, b) => Number(a) - Number(b))
    .map((k) => [
      Number(k),
      obj[k] === null ? null : [...obj[k]].sort((a, b) => a - b),
    ]);
}
