import InsuranceRateInfo from "./InsuranceRateInfo";
import DeleteOutlineOutlinedIcon from "@mui/icons-material/DeleteOutlineOutlined";
import AddOutlinedIcon from "@mui/icons-material/AddOutlined";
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
  Grid,
  IconButton,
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
  setInsuranceSiteEnabled,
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
                اطلاعات هویتی را بررسی کنید. مدارک قرارداد قبلی منتقل نمی‌شوند. برای این دوره مدارک لازم را دوباره بارگذاری کنید.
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

function ContractRates({ settings, setSettings }) {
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
    <>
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
          ستون «مبلغ حق بیمه» فایل اکسل بر اساس همین جدول و سن هر نفر محاسبه می‌شود.
          برای دوره پایان‌یافته، سن در پایان قرارداد ملاک است. شخص اصلی و اعضای تحت تکفل با نرخ «تحت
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
    </>
  );
}

export function PolicyEditor({ period, onSaved, Settings }) {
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
      number: editing ? base.number || "" : "",
      hire_enabled: base.hire_enabled ?? !(editing && base.undated),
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
      notes: base.notes || settings.notes,
      ...(editing
        ? {
            id: base.id,
            start: base.start || "",
            end: base.end || "",
            opens: base.opens || "",
            closes: base.closes || "",
          }
        : {}),
    });
  }
  async function save() {
    setBusy(true);
    setError("");
    try {
      const { id, ...payload } = form;
      const { data } = await apiClient.post(
        "/insurance/contracts",
        payload,
        { params: { contract_id: id } },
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
  async function toggleSite(id, enabled) {
    setBusy(true);
    setError("");
    try {
      setSites(await setInsuranceSiteEnabled(id, enabled));
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  }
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
        {period.undated ? (
          <Box sx={{ my: 2 }}>
            <Alert severity="info">
              این قرارداد از سوابق قبلی وارد شده است. در اولین ویرایش، تاریخ‌ها و سایت‌های مشمول را مشخص کنید.
              پس از ذخیره، تقویم قرارداد جایگزین کلیدهای ثبت‌نام قبلی می‌شود.
            </Alert>
            {!period.private_only && !period.archived && (
              <details>
                <summary>ثبت‌نام عمومی سایت‌ها تا پیش از تعیین تاریخ قرارداد</summary>
                {sites.map((site) => (
                  <FormControlLabel key={site.site_id} label={site.site_name}
                    control={<Checkbox checked={site.enabled} disabled={busy}
                      onChange={(e) => toggleSite(site.site_id, e.target.checked)} />} />
                ))}
              </details>
            )}
          </Box>
        ) : (
          <Box sx={{ my: 2 }}>
            <Typography>
              قرارداد از {fa(period.start)} تا {fa(period.end)} · ثبت‌نام از{" "}
              {fa(period.opens)} تا {fa(period.closes)}
            </Typography>
            <Typography>
              حداقل سابقه {fa(period.wait)}{" "}
              {period.unit === "days" ? "روز" : "ماه"} · مهلت استخدام{" "}
              {fa(period.days)} روز · صدور خودکار {period.hire_enabled === false ? "غیرفعال" : "فعال"}
            </Typography>
            <Typography>
              {sites
                .filter((s) => period.sites.includes(s.site_id))
                .map((s) => s.site_name)
                .join("، ")}
            </Typography>
            <details>
              <summary>نرخ‌ها و توضیحات</summary>
              <InsuranceRateInfo rateTable={period.rate_table} notes={period.notes} />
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
            <Button variant="outlined" disabled={!settings || busy} onClick={() => start(true, true)}>
              ویرایش قرارداد
            </Button>
          )}
        </Stack>
      </Card>)}
      {error && !form && <Alert severity="error">{error}</Alert>}
      <Button onClick={() => setAdvanced(!advanced)}>
        تنظیمات مشترک، اطلاعیه‌ها و راهنمای فاکتورها
      </Button>
      {advanced && settings && <Settings settings={settings} setSettings={setSettings} />}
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
              {form.id && period.undated && (
                <Alert severity="warning">
                  تاریخ‌های واقعی را وارد کنید. پس از ذخیره، ثبت‌نام عمومی برای همه سایت‌های انتخابی
                  طبق تقویم قرارداد انجام می‌شود، حتی اگر کلید قبلی سایت خاموش بوده باشد.
                </Alert>
              )}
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
              <FormControlLabel
                control={<Checkbox checked={form.hire_enabled}
                  onChange={(e) => patch({ hire_enabled: e.target.checked })} />}
                label="صدور خودکار مهلت و اطلاعیه برای تازه‌استخدام‌ها"
              />
              {form.template === "iran" && (
                <Alert severity="info">
                  قالب فعلی پرتال شامل کد ثابت ۲۳ برای لیست اولیه و ۱۲ ماه پوشش
                  است. قبل از ارسال تغییرات میان‌دوره‌ای، الزامات بیمه‌گر را
                  بررسی کنید.
                </Alert>
              )}
              <Divider />
              <ContractRates settings={form} setSettings={setForm} />
              <Alert severity="info">
                {form.id
                  ? "ثبت‌نام‌ها و مدارک حفظ می‌شوند. تاریخ‌ها و سایت‌ها روی دسترسی و اطلاعیه‌های بعدی اثر دارند. خروجی‌های بعدی با نرخ و قالب انتخابی ساخته می‌شوند."
                  : "با شروع ثبت‌نام، اطلاعیه برای افراد واجد شرایط ارسال می‌شود."}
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
                form.wait === "" || !Number.isInteger(+form.wait) || +form.wait < 0 ||
                +form.wait > (form.unit === "months" ? 240 : 3650) ||
                !Number.isInteger(+form.days) || +form.days < 1 || +form.days > 365 ||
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
