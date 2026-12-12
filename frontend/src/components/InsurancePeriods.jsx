import { useEffect, useState } from "react";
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
  Divider,
  FormControlLabel,
  MenuItem,
  Pagination,
  Stack,
  TextField,
  Typography,
} from "@mui/material";
import JalaliCalendarField from "./JalaliCalendarField";
import { apiClient } from "../api/client";
import {
  fetchInsuranceSettings,
  fetchInsuranceSiteStatuses,
} from "../api/insurance";
import useDebounced from "../hooks/useDebounced";

const errorText = (e) =>
  typeof e.response?.data?.detail === "string"
    ? e.response.data.detail
    : "اطلاعات و ارتباط با سرور را بررسی کنید.";
const fa = (text) => String(text ?? "—").replace(/\d/g, (d) => "۰۱۲۳۴۵۶۷۸۹"[d]);
const dates = {
  start: "شروع قرارداد",
  end: "پایان قرارداد",
  opens: "شروع ثبت‌نام",
  closes: "پایان ثبت‌نام",
};
const states = {
  pending: "منتظر تصمیم",
  approved: "تأیید شد",
  rejected: "رد شد",
  new: "بررسی نشده",
  done: "ثبت شد",
  reviewed: "بررسی شده",
  sent: "ارسال به بیمه‌گر",
  applied: "اعمال شده",
};

const grid = {
  display: "grid",
  gap: 2,
  gridTemplateColumns: { xs: "minmax(0,1fr)", sm: "repeat(2,minmax(0,1fr))" },
};
export function PeriodSelect({ choices, value, onChange }) {
  return (
    <TextField
      select
      size="small"
      label="دوره قرارداد"
      value={value}
      fullWidth
      onChange={(e) => onChange(Number(e.target.value))}
      sx={{ my: 2 }}
    >
      {choices.map((c) => (
        <MenuItem key={c.id} value={c.id}>
          {c.title}
          {c.archived ? " · آرشیو" : ""}
        </MenuItem>
      ))}
    </TextField>
  );
}

export function PersonalPeriod({ data, select, edit, confirm, completed }) {
  const [open, setOpen] = useState(false);
  const [reason, setReason] = useState("");
  const [note, setNote] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const c = data.period;
  if (!c) return null;
  async function send(action) {
    if (
      action === "decline" &&
      !window.confirm(
        "عدم تمایل به ثبت‌نام در این دوره ثبت شود؟ تا پایان مهلت می‌توانید دوباره ثبت‌نام کنید.",
      )
    )
      return;
    setBusy(true);
    try {
      await apiClient.post(
        "/insurance/me/actions",
        { action, reason, note },
        { params: { contract_id: c.id } },
      );
      select(c.id);
    } catch (e) {
      setError(errorText(e));
      setBusy(false);
    }
  }
  return (
    <Stack spacing={1.25} sx={{ my: 2 }}>
      <PeriodSelect choices={c.choices} value={c.id} onChange={select} />
      {c.start && (
        <Typography variant="body2">
          دوره قرارداد از {fa(c.start)} تا {fa(c.end)}
        </Typography>
      )}
      {data.registration?.coverage_start && (
        <Typography variant="body2">
          شروع پوشش شما از {fa(data.registration.coverage_start)}
        </Typography>
      )}
      {c.withdrawn && (
        <Alert severity="warning">
          این ثبت‌نام از فهرست فعال خارج شده است. برای بازگردانی با منابع انسانی
          تماس بگیرید.
        </Alert>
      )}
      {c.archived && (
        <Alert severity="info">
          این دوره به پایان رسیده است. اطلاعات آن فقط برای مشاهده در دسترس است.
        </Alert>
      )}
      {c.request && (
        <Alert severity={c.request.state === "rejected" ? "warning" : "info"}>
          {c.request.reason} · {states[c.request.state]}{" "}
          {c.request.response && " — " + c.request.response}
        </Alert>
      )}
      {c.can_request && (
        <Button variant="contained" onClick={() => setOpen(true)}>
          درخواست تغییرات بیمه
        </Button>
      )}
      {c.enabled && !completed && (
        <>
          {c.declined && (
            <Alert severity="info">
              عدم تمایل شما ثبت شد. با ثبت نهایی تا پایان مهلت می‌توانید تصمیم
              خود را تغییر دهید.
            </Alert>
          )}
          {data.previous && (
            <Card variant="outlined" sx={{ p: 2 }}>
              <Typography fontWeight={700}>
                اطلاعات دوره قبل برای شما آماده است
              </Typography>
              <Typography variant="body2" sx={{ my: 1 }}>
                اطلاعات را بررسی کنید. فقط با تأیید نهایی در این دوره ثبت‌نام
                می‌شوید.
              </Typography>
              <Stack direction="row" gap={1} flexWrap="wrap">
                <Button variant="contained" onClick={confirm}>
                  بررسی و تأیید اطلاعات قبلی
                </Button>
                <Button onClick={edit}>ویرایش و ثبت‌نام</Button>
              </Stack>
            </Card>
          )}
          {!c.declined && (
            <Button
              color="inherit"
              disabled={busy}
              onClick={() => send("decline")}
            >
              تمایلی به ثبت‌نام ندارم
            </Button>
          )}
        </>
      )}
      {error && !open && <Alert severity="error">{error}</Alert>}
      <Dialog
        open={open}
        onClose={() => setOpen(false)}
        fullWidth
        maxWidth="xs"
      >
        <DialogTitle>درخواست تغییرات بیمه</DialogTitle>
        <DialogContent>
          <Stack spacing={2} sx={{ pt: 1 }}>
            <TextField
              label="نوع تغییر"
              select
              value={reason}
              onChange={(e) => setReason(e.target.value)}
            >
              {c.reasons.map((r) => (
                <MenuItem key={r} value={r}>
                  {r}
                </MenuItem>
              ))}
            </TextField>
            <TextField
              multiline
              rows={3}
              label="توضیحات"
              value={note}
              onChange={(e) => setNote(e.target.value)}
              inputProps={{ maxLength: 1000 }}
            />
            <Typography variant="body2">
              پس از موافقت منابع انسانی، مهلت ویرایش برایتان باز می‌شود. سپس
              تغییرات را در فرم ثبت کنید.
            </Typography>
            {error && <Alert severity="error">{error}</Alert>}
          </Stack>
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setOpen(false)}>انصراف</Button>
          <Button
            variant="contained"
            disabled={!reason || !note.trim() || busy}
            onClick={() => send("request")}
          >
            ارسال درخواست
          </Button>
        </DialogActions>
      </Dialog>
    </Stack>
  );
}

export function Coverage({ reg, refresh }) {
  const [value, setValue] = useState(reg.coverage_start);
  const [error, setError] = useState("");
  async function save() {
    try {
      await apiClient.post("/insurance/registrations/" + reg.id + "/coverage", {
        action: "coverage",
        date: value,
      });
      setError("");
      refresh();
    } catch (e) {
      setError(errorText(e));
    }
  }
  return (
    <Box sx={{ mb: 2 }}>
      <Stack direction="row" alignItems="center" flexWrap="wrap" gap={1}>
        <JalaliCalendarField
          label="تاریخ شروع پوشش"
          value={value}
          onChange={setValue}
        />
        <Button
          disabled={!value || value === reg.coverage_start}
          onClick={save}
        >
          ذخیره تاریخ پوشش
        </Button>
      </Stack>
      {error && <Alert severity="error">{error}</Alert>}
    </Box>
  );
}

function LegacyEditor({ period, onSaved, editable }) {
  const [form, setForm] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  function open() {
    setError("");
    setForm({
      title: period.title,
      number: period.number || "",
      wait: period.wait ?? 90,
      unit: period.unit || "days",
      days: period.days ?? 7,
      hire_enabled: period.hire_enabled ?? false,
    });
  }
  async function save() {
    setBusy(true);
    setError("");
    try {
      await apiClient.put("/insurance/contracts/legacy", form);
      setForm(null);
      onSaved(1);
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  }
  const patch = (fields) => setForm({ ...form, ...fields });
  const valid = form && form.title.trim() && form.wait !== "" && form.days !== "" &&
    Number.isInteger(+form.wait) && +form.wait >= 0 && +form.wait <= (form.unit === "days" ? 3650 : 240) &&
    Number.isInteger(+form.days) && +form.days >= 1 && +form.days <= 365;
  return (
    <Stack spacing={1} alignItems="flex-start" sx={{ my: 2 }}>
      <Typography>
        {period.wait != null
          ? `حداقل سابقه ${fa(period.wait)} ${period.unit === "days" ? "روز" : "ماه شمسی"} · مهلت تازه‌استخدام‌ها ${fa(period.days)} روز`
          : "حداقل سابقه و مهلت تازه‌استخدام‌ها هنوز تعیین نشده است."}
      </Typography>
      <Typography variant="body2" color="text.secondary">
        {period.archived ? "قرارداد آرشیو شده است." : period.hire_enabled
          ? "صدور مهلت خودکار فعال است. ثبت‌نام اول به مهلت اختصاصی نیاز دارد."
          : "صدور مهلت خودکار غیرفعال است."}
      </Typography>
      {editable && !period.archived && (
        <Button variant="outlined" onClick={open}>ویرایش قرارداد اولیه</Button>
      )}
      {form && (
        <Dialog open fullWidth maxWidth="sm" onClose={() => !busy && setForm(null)}>
          <DialogTitle>ویرایش قرارداد اولیه</DialogTitle>
          <DialogContent dividers>
            <Stack spacing={2}>
              <TextField label="عنوان قرارداد" value={form.title} inputProps={{ maxLength: 150 }}
                onChange={(e) => patch({ title: e.target.value })} />
              <TextField label="شماره قرارداد" value={form.number} inputProps={{ maxLength: 80 }}
                onChange={(e) => patch({ number: e.target.value })} />
              <Stack direction="row" spacing={1}>
                <TextField fullWidth label="حداقل سابقه" type="number" value={form.wait}
                  inputProps={{ min: 0, max: form.unit === "days" ? 3650 : 240 }}
                  helperText={form.unit === "days" ? "۰ تا ۳۶۵۰ روز" : "۰ تا ۲۴۰ ماه"}
                  onChange={(e) => patch({ wait: e.target.value })} />
                <TextField select label="واحد" sx={{ minWidth: 130 }} value={form.unit}
                  onChange={(e) => patch({ unit: e.target.value })}>
                  <MenuItem value="days">روز</MenuItem>
                  <MenuItem value="months">ماه شمسی</MenuItem>
                </TextField>
              </Stack>
              <TextField label="مهلت ثبت‌نام تازه‌استخدام‌ها (روز)" type="number" value={form.days}
                inputProps={{ min: 1, max: 365 }} helperText="۱ تا ۳۶۵ روز، از روز تکمیل حداقل سابقه"
                onChange={(e) => patch({ days: e.target.value })} />
              <FormControlLabel control={<Checkbox checked={form.hire_enabled}
                onChange={(e) => patch({ hire_enabled: e.target.checked })} />}
                label="صدور خودکار مهلت و ارسال اطلاعیه به تازه‌استخدام‌ها" />
              <Alert severity="info">
                {form.hire_enabled
                  ? "ثبت‌نام اول فقط در مهلت اختصاصی ممکن است. برای افراد واجد شرایطی که هنوز در بازه ثبت‌نام هستند، حتی در صورت بسته بودن ثبت‌نام عمومی سایت، مهلت صادر می‌شود. برای سایر افراد می‌توانید مهلت دستی بدهید."
                  : "حداقل سابقه و مهلت خودکار اعمال نمی‌شوند. ثبت‌نام عمومی تابع تنظیمات هر سایت است."}
              </Alert>
              <Typography variant="body2">
                ثبت‌نام‌ها، مدارک، کدهای بیمه ایران و مهلت‌های صادرشده حفظ می‌شوند.
              </Typography>
              {error && <Alert severity="error">{error}</Alert>}
            </Stack>
          </DialogContent>
          <DialogActions>
            <Button disabled={busy} onClick={() => setForm(null)}>انصراف</Button>
            <Button variant="contained" disabled={busy || !valid} onClick={save}>ذخیره تغییرات</Button>
          </DialogActions>
        </Dialog>
      )}
    </Stack>
  );
}

export function PolicyEditor({ period, onSaved, Settings, hasLegacy = false }) {
  const [form, setForm] = useState(null);
  const [sites, setSites] = useState([]);
  const [settings, setSettings] = useState(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [advanced, setAdvanced] = useState(false);
  useEffect(() => {
    Promise.all([fetchInsuranceSiteStatuses(), fetchInsuranceSettings()])
      .then(([s, d]) => {
        setSites(s);
        setSettings(d);
      })
      .catch((e) => setError(errorText(e)));
  }, []);
  function start(copy, editing = false) {
    const base = copy ? period : {};
    setError("");
    setForm({
      title: editing ? base.title : "",
      insurer: base.insurer || "",
      number: editing ? base.number : "",
      sites: base.sites?.length ? base.sites : sites.map((s) => s.site_id),
      start: "",
      end: "",
      opens: "",
      closes: "",
      unit: base.unit || "days",
      wait: base.wait ?? 90,
      days: base.days || 7,
      template: base.template || (copy ? "iran" : "general"),
      rate_table: base.rate_table || settings.rate_table,
      notes: (base.notes || settings.notes).join("\n"),
      ...(editing
        ? {
            id: base.id,
            start: base.start,
            end: base.end,
            opens: base.opens,
            closes: base.closes,
          }
        : {}),
    });
  }
  async function save() {
    setBusy(true);
    setError("");
    try {
      const { data } = await apiClient.post(
        "/insurance/contracts",
        { ...form, notes: form.notes.split("\n").filter(Boolean) },
        { params: { contract_id: form.id } },
      );
      setForm(null);
      onSaved(data.id);
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  }
  const patch = (x) => setForm({ ...form, ...x });
  const table = form?.rate_table;
  const rates = (rows) => patch({ rate_table: { ...table, rows } });
  return (
    <Stack spacing={2}>
      {!period ? (
        <Card variant="outlined" sx={{ p: 3, textAlign: "center" }}>
          <Typography sx={{ mb: 2 }}>هنوز قراردادی برای بیمه تکمیلی تعریف نشده است.</Typography>
          <Button variant="contained" disabled={!settings} onClick={() => start(false)}>
            ایجاد اولین قرارداد
          </Button>
        </Card>
      ) : (<Card variant="outlined" sx={{ p: 2 }}>
        <Typography variant="h6">{period.title}</Typography>
        <Typography>
          {period.insurer} {period.number && " · " + period.number} ·{" "}
          {period.template === "iran"
            ? "قالب فعلی بیمه ایران"
            : "اکسل عمومی فارسی"}
        </Typography>
        {period.id === 1 ? (
          <LegacyEditor key={period.id} period={period} editable={settings?.editable} onSaved={onSaved} />
        ) : (
          <Box sx={{ my: 2 }}>
            <Typography>
              قرارداد از {fa(period.start)} تا {fa(period.end)} · ثبت‌نام از{" "}
              {fa(period.opens)} تا {fa(period.closes)}
            </Typography>
            <Typography>
              حداقل سابقه {fa(period.wait)}{" "}
              {period.unit === "days" ? "روز" : "ماه"} · مهلت استخدام{" "}
              {fa(period.days)} روز
            </Typography>
            <Typography>
              {sites
                .filter((s) => period.sites.includes(s.site_id))
                .map((s) => s.site_name)
                .join("، ")}
            </Typography>
            <details>
              <summary>نرخ‌ها و توضیحات</summary>
              {period.rate_table.rows.map((r, i) => (
                <Typography key={i}>
                  {r.age_label} · تحت تکفل {fa(r.dependent)} · غیر تحت تکفل{" "}
                  {fa(r.non_dependent)} {period.rate_table.unit}
                </Typography>
              ))}
              {period.notes.map((n, i) => (
                <Typography key={i}>{n}</Typography>
              ))}
            </details>
          </Box>
        )}
        <Stack direction="row" gap={1} flexWrap="wrap">
          <Button
            disabled={!settings}
            variant="contained"
            onClick={() => start(false)}
          >
            قرارداد جدید
          </Button>
          <Button
            disabled={!settings}
            variant="outlined"
            onClick={() => start(true)}
          >
            ایجاد از روی این قرارداد
          </Button>
          {period.editable && (
            <Button disabled={!settings} onClick={() => start(true, true)}>
              ویرایش پیش از شروع
            </Button>
          )}
        </Stack>
      </Card>)}
      {error && !form && <Alert severity="error">{error}</Alert>}
      <Button onClick={() => setAdvanced(!advanced)}>
        تنظیمات مشترک، اطلاعیه‌ها و راهنمای فاکتورها
      </Button>
      {advanced && <Settings hasLegacy={hasLegacy} />}
      {form && (
        <Dialog
          open
          fullWidth
          maxWidth="md"
          onClose={() => !busy && setForm(null)}
        >
          <DialogTitle>
            {form.id ? "ویرایش قرارداد" : "ایجاد قرارداد بیمه"}
          </DialogTitle>
          <DialogContent dividers>
            <Stack spacing={2}>
              <Box sx={grid}>
                {Object.entries({
                  title: "عنوان قرارداد",
                  insurer: "شرکت بیمه",
                  number: "شماره قرارداد (اختیاری)",
                }).map(([k, label]) => (
                  <TextField
                    key={k}
                    size="small"
                    value={form[k]}
                    label={label}
                    onChange={(e) => patch({ [k]: e.target.value })}
                  />
                ))}
                <TextField
                  size="small"
                  select
                  label="قالب خروجی"
                  value={form.template}
                  onChange={(e) => patch({ template: e.target.value })}
                >
                  <MenuItem value="iran">بیمه ایران · قالب فعلی پرتال</MenuItem>
                  <MenuItem value="general">
                    عمومی فارسی بدون کد بیمه‌گر
                  </MenuItem>
                </TextField>
              </Box>
              <Box>
                <Typography fontWeight={700}>سایت‌های مشمول</Typography>
                {sites.map((s) => (
                  <FormControlLabel
                    key={s.site_id}
                    label={s.site_name}
                    control={
                      <Checkbox
                        disabled={!!form.id}
                        checked={form.sites.includes(s.site_id)}
                        onChange={(e) =>
                          patch({
                            sites: e.target.checked
                              ? [...form.sites, s.site_id]
                              : form.sites.filter((x) => x !== s.site_id),
                          })
                        }
                      />
                    }
                  />
                ))}
              </Box>
              <Box sx={grid}>
                {Object.entries(dates).map(([k, label]) => (
                  <JalaliCalendarField
                    key={k}
                    required
                    label={label}
                    value={form[k]}
                    onChange={(v) => patch({ [k]: v })}
                  />
                ))}
              </Box>
              <Box sx={grid}>
                <Stack direction="row" spacing={1}>
                  <TextField
                    fullWidth
                    size="small"
                    type="number"
                    label="حداقل سابقه"
                    value={form.wait}
                    onChange={(e) => patch({ wait: e.target.value })}
                  />
                  <TextField
                    select
                    size="small"
                    value={form.unit}
                    onChange={(e) => patch({ unit: e.target.value })}
                  >
                    <MenuItem value="days">روز</MenuItem>
                    <MenuItem value="months">ماه شمسی</MenuItem>
                  </TextField>
                </Stack>
                <TextField
                  size="small"
                  type="number"
                  label="مهلت جدیدالاستخدام (روز)"
                  value={form.days}
                  onChange={(e) => patch({ days: e.target.value })}
                />
              </Box>
              {form.template === "iran" && (
                <Alert severity="info">
                  قالب فعلی پرتال شامل کد ثابت ۲۳ برای لیست اولیه و ۱۲ ماه پوشش
                  است. قبل از ارسال تغییرات میان‌دوره‌ای، الزامات بیمه‌گر را
                  بررسی کنید.
                </Alert>
              )}
              <Divider />
              <Typography fontWeight={700}>
                حق بیمه هر نفر ({table.unit})
              </Typography>
              {table.rows.map((r, i) => (
                <Box
                  key={i}
                  sx={{
                    ...grid,
                    gridTemplateColumns: {
                      xs: "1fr 1fr",
                      md: "repeat(5,1fr) auto",
                    },
                  }}
                >
                  {Object.entries({
                    age_label: "عنوان سن",
                    age_from: "از سن",
                    age_to: "تا سن",
                    dependent: "تحت تکفل",
                    non_dependent: "غیر تحت تکفل",
                  }).map(([k, label]) => (
                    <TextField
                      key={k}
                      label={label}
                      type={k === "age_label" ? "text" : "number"}
                      size="small"
                      value={r[k] ?? ""}
                      onChange={(e) =>
                        rates(
                          table.rows.map((x, j) =>
                            i === j ? { ...x, [k]: e.target.value } : x,
                          ),
                        )
                      }
                    />
                  ))}
                  <Button
                    color="error"
                    disabled={table.rows.length === 1}
                    onClick={() => rates(table.rows.filter((_, j) => j !== i))}
                  >
                    حذف نرخ
                  </Button>
                </Box>
              ))}
              <Button
                onClick={() =>
                  rates([
                    ...table.rows,
                    { age_label: "", dependent: 0, non_dependent: 0 },
                  ])
                }
              >
                افزودن رده سنی
              </Button>
              <TextField
                multiline
                minRows={3}
                label="توضیحات برای پرسنل (هر نکته یک خط)"
                value={form.notes}
                onChange={(e) => patch({ notes: e.target.value })}
              />
              <Alert severity="info">
                با شروع ثبت‌نام، اطلاعیه برای افراد واجد شرایط ارسال می‌شود. پس
                از شروع ثبت‌نام یا قرارداد، مشخصات دوره قفل می‌شود.
              </Alert>
              {error && <Alert severity="error">{error}</Alert>}
            </Stack>
          </DialogContent>
          <DialogActions>
            <Button disabled={busy} onClick={() => setForm(null)}>
              انصراف
            </Button>
            <Button
              disabled={
                busy ||
                !form.title.trim() ||
                !form.insurer.trim() ||
                !form.sites.length ||
                Object.keys(dates).some((k) => !form[k])
              }
              variant="contained"
              onClick={save}
            >
              ذخیره قرارداد
            </Button>
          </DialogActions>
        </Dialog>
      )}
    </Stack>
  );
}

export function Changes({ period, canManage, Detail, onDecision }) {
  const [data, setData] = useState(null);
  const [kind, setKind] = useState("");
  const [page, setPage] = useState(1);
  const [text, setText] = useState("");
  const search = useDebounced(text, 300);
  const [selected, setSelected] = useState(null);
  const [note, setNote] = useState("");
  const [days, setDays] = useState(7);
  const [detail, setDetail] = useState(null);
  const [busy, setBusy] = useState(false);
  const [tick, refresh] = useState(0);
  const [error, setError] = useState("");
  useEffect(() => {
    let active = true;
    setError("");
    setData(null);
    apiClient
      .get("/insurance/activity", {
        params: { contract_id: period.id, page, kind, search },
      })
      .then((r) => {
        if (active) setData(r.data);
      })
      .catch((e) => {
        if (active) setError(errorText(e));
      });
    return () => {
      active = false;
    };
  }, [period.id, page, kind, search, tick]);
  async function act(action) {
    setBusy(true);
    try {
      const path =
        action === "restore"
          ? "/insurance/registrations/" +
            selected.data.registration_id +
            "/coverage"
          : "/insurance/activity/" + selected.id;
      await apiClient.post(path, { action, note, days });
      if (selected.state === "pending") onDecision();
      setSelected(null);
      setPage(1);
      refresh((v) => v + 1);
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  }
  const info = selected?.data;
  return (
    <Stack spacing={2}>
      <Box sx={grid}>
        <TextField
          label="جستجو با نام یا کد پرسنلی"
          value={text}
          size="small"
          onChange={(e) => {
            setText(e.target.value);
            setPage(1);
          }}
        />
        <TextField
          select
          label="نوع فعالیت"
          size="small"
          value={kind}
          onChange={(e) => {
            setKind(e.target.value);
            setPage(1);
          }}
        >
          {Object.entries({
            "": "همه",
            pending: "منتظر تصمیم",
            new: "بررسی نشده",
            request: "درخواست تغییرات",
            registered: "ثبت‌نام جدید",
            edited: "ویرایش‌ها",
            declined: "عدم تمایل",
            coverage: "شروع پوشش",
            withdrawn: "خروج از فهرست",
            rejected_doc: "رد مدرک",
          }).map(([k, v]) => (
            <MenuItem key={k} value={k}>
              {v}
            </MenuItem>
          ))}
        </TextField>
      </Box>
      {error && !selected && <Alert severity="error">{error}</Alert>}
      {!data && !error && <CircularProgress />}
      {data && !data.total && <Alert severity="info">موردی یافت نشد.</Alert>}
      {data?.items.map((r) => (
        <Card key={r.id} variant="outlined" sx={{ p: 2 }}>
          <Stack direction="row" alignItems="center" flexWrap="wrap" gap={1}>
            <Box sx={{ flex: 1, minWidth: 170 }}>
              <Typography fontWeight={700}>{r.employee}</Typography>
              <Typography>
                {r.data.title} {r.data.reason && " · " + r.data.reason}
              </Typography>
              <Typography variant="caption" color="text.secondary">
                {new Date(r.at).toLocaleString("fa-IR")}
              </Typography>
            </Box>
            <Chip
              size="small"
              label={states[r.state]}
              color={r.state === "pending" ? "warning" : "default"}
            />
            <Button
              onClick={() => {
                setSelected(r);
                setError("");
                setNote("");
                setDays(period.days || 7);
              }}
            >
              جزئیات
            </Button>
          </Stack>
        </Card>
      ))}
      {data?.total > 20 && (
        <Pagination
          count={Math.ceil(data.total / 20)}
          page={page}
          onChange={(_, v) => setPage(v)}
        />
      )}
      {info && (
        <Dialog
          open
          fullWidth
          maxWidth="sm"
          onClose={() => !busy && setSelected(null)}
        >
          <DialogTitle>
            {selected.employee} · {info.title}
          </DialogTitle>
          <DialogContent dividers>
            <Stack spacing={2}>
              {info.reason && (
                <Typography fontWeight={700}>{info.reason}</Typography>
              )}
              {info.note && (
                <Typography
                  sx={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}
                >
                  {info.note}
                </Typography>
              )}
              {info.response && <Alert severity="info">{info.response}</Alert>}
              {info.until && (
                <Typography>
                  مهلت تا {new Date(info.until).toLocaleString("fa-IR")}
                </Typography>
              )}
              {info.changes?.length > 0 && (
                <>
                  <Box sx={{ ...grid, gridTemplateColumns: "1fr 1fr" }}>
                    <b>قبل از تغییر</b>
                    <b>بعد از تغییر</b>
                  </Box>
                  {info.changes.map(([label, before, after]) => (
                    <Box
                      key={label}
                      sx={{
                        borderTop: 1,
                        borderColor: "divider",
                        pt: 1,
                        overflowWrap: "anywhere",
                      }}
                    >
                      <Typography variant="caption" color="text.secondary">
                        {label}
                      </Typography>
                      <Box sx={{ ...grid, gridTemplateColumns: "1fr 1fr" }}>
                        <bdi>{before || "—"}</bdi>
                        <bdi>{after || "—"}</bdi>
                      </Box>
                    </Box>
                  ))}
                </>
              )}
              {selected.kind === "edited" && !info.changes?.length && (
                <Typography>ثبت مجدد بدون تغییر اطلاعات</Typography>
              )}
              {info.registration_id && (
                <Button onClick={() => setDetail(info.registration_id)}>
                  مشاهده ثبت‌نام
                </Button>
              )}
              {canManage && selected.state === "pending" && (
                <>
                  <TextField
                    label="مهلت ویرایش (روز)"
                    value={days}
                    type="number"
                    onChange={(e) => setDays(e.target.value)}
                  />
                  <TextField
                    multiline
                    label="پاسخ به پرسنل"
                    value={note}
                    onChange={(e) => setNote(e.target.value)}
                  />
                  <Stack direction="row" spacing={1}>
                    <Button
                      variant="contained"
                      disabled={busy || period.archived}
                      onClick={() => act("approve")}
                    >
                      تأیید و باز کردن مهلت
                    </Button>
                    <Button
                      color="error"
                      disabled={busy}
                      onClick={() => act("reject")}
                    >
                      رد درخواست
                    </Button>
                  </Stack>
                </>
              )}
              {canManage &&
                selected.kind === "withdrawn" &&
                !period.archived && (
                  <Button disabled={busy} onClick={() => act("restore")}>
                    بازگردانی ثبت‌نام به فهرست
                  </Button>
                )}
              {canManage &&
                ["registered", "edited"].includes(selected.kind) && (
                  <Stack direction="row" flexWrap="wrap" gap={1}>
                    {["reviewed", "sent", "applied"].map((k) => (
                      <Button
                        key={k}
                        disabled={busy || k === selected.state}
                        variant="outlined"
                        onClick={() => act(k)}
                      >
                        {states[k]}
                      </Button>
                    ))}
                  </Stack>
                )}
              {error && <Alert severity="error">{error}</Alert>}
            </Stack>
          </DialogContent>
          <DialogActions>
            <Button onClick={() => setSelected(null)}>بستن</Button>
          </DialogActions>
        </Dialog>
      )}
      {detail && (
        <Detail
          id={detail}
          canManage={
            canManage && !period.archived && selected?.kind !== "withdrawn"
          }
          onClose={() => setDetail(null)}
          onChanged={() => refresh((v) => v + 1)}
          onDeleted={() => {
            setDetail(null);
            setSelected(null);
            refresh((v) => v + 1);
          }}
        />
      )}
    </Stack>
  );
}
