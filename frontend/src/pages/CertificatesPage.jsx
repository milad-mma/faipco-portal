import CertificateWorklist from "../components/CertificateWorklist";
import NotificationTemplatesEditor from "../components/NotificationTemplatesEditor";
import ExpandMore from "@mui/icons-material/ExpandMore";
import { useRef, useCallback, useEffect, useState } from "react";
import {
  Box,
  Stack,
  Card,
  Typography,
  Button,
  TextField,
  Autocomplete,
  MenuItem,
  Alert,
  useMediaQuery,
  CardContent,
  CircularProgress,
  Dialog,
  DialogContent,
  DialogTitle,
  DialogActions,
  Radio,
  RadioGroup,
  Switch,
  Pagination,
  PaginationItem,
  Table,
  TableHead,
  TableBody,
  TableCell,
  TableRow,
  TablePagination,
  Checkbox,
  FormControlLabel,
  Chip,
  Accordion,
  AccordionSummary,
  AccordionDetails,
  Divider,
  LinearProgress,
} from "@mui/material";
import { useSearchParams } from "react-router-dom";
import {
  LoanSteps,
  LoanHistory,
  LoanStatusChip,
  formatDateTime,
} from "../components/loans/LoanShared";
import PillTabs from "../components/PillTabs";
import AccessGateDialog from "../components/AccessGateDialog";
import { useAccessGateStatus } from "../hooks/useAccessGateStatus";
import NoteDialog from "../components/NoteDialog";
import ResultDialog from "../components/ResultDialog";
const fa = (n) => Number(n || 0).toLocaleString("fa-IR");
import BackLink from "../components/BackLink";
import { apiClient } from "../api/client";
const api = "/certificates";
const cardDefaults = {
  request_title: "گواهی اشتغال به کار و کسر از حقوق",
  request_guide:
    "پس از اعلام آمادگی، گواهی را حضوری از منابع انسانی محل کارتان دریافت کنید.",
};
const kinds = {
  employment: "گواهی اشتغال به کار",
  deduction: "گواهی کسر از حقوق",
};
const steps = {
  receive: "دریافت نسخه فیزیکی",
  voidReview: "بررسی ابطال",
  unit: "سرپرست واحد",
  hr: "منابع انسانی سایت",
  manager: "مدیر سایت",
  hq: "منابع انسانی دفتر مرکزی",
  issue: "صدور در سایت",
  issueHQ: "صدور در دفتر مرکزی",
  delivery: "تحویل حضوری",
};
const labels = {
  receive: "ثبت دریافت نسخه فیزیکی",
  transit: "در انتظار دریافت نسخه فیزیکی",
  redirect: "ارجاع تحویل به سایت مبدأ",
  withdraw: "حذف درخواست",
  withdrawn: "حذف‌شده توسط متقاضی",
  request_void: "درخواست ابطال",
  void_pending: "در انتظار بررسی ابطال",
  approve_void: "تأیید ابطال",
  deny_void: "رد ابطال",
  voided: "باطل شده",
  pending: "در انتظار اقدام",
  issued: "آماده تحویل",
  delivered: "تحویل شده",
  rejected: "رد شده",
  returned: "نیازمند اصلاح",
  submit: "ثبت درخواست",
  approve: "تأیید",
  reject: "رد درخواست",
  return: "بازگشت برای اصلاح",
  refer: "ارجاع به دفتر مرکزی",
  issue: "صدور نهایی",
  deliver: "ثبت تحویل",
  active: "تعهد فعال",
  settled: "تسویه",
  void: "ابطال",
  transfer: "انتقال مسئول",
  resubmit: "ارسال مجدد",
};
const empty = {
  kind: "employment",
  recipient: "",
  reason: "",
  father: "",
  branch: "",
  borrower: "",
  guarantee: false,
};
function errorText(e) {
  const msg = e.response?.data?.detail;
  return typeof msg === "string"
    ? msg
    : "عملیات انجام نشد. اطلاعات فرم و ارتباط با سرور را بررسی کنید.";
}
function Choice({ label, value, options, change }) {
  return (
    <TextField
      select
      size="small"
      fullWidth
      label={label}
      value={value ?? ""}
      onChange={(e) => change(e.target.value)}
    >
      {Object.entries(options).map(([v, t]) => (
        <MenuItem key={v} value={v}>
          {t}
        </MenuItem>
      ))}
    </TextField>
  );
}
function Person({ people, value, change, label, multiple = false }) {
  return (
    <Autocomplete
      multiple={multiple}
      options={people}
      getOptionDisabled={(p) =>
        p.assignable === false && label !== "انتخاب پرسنل"
      }
      getOptionLabel={(p) =>
        p.label +
        (p.assignable === false && label !== "انتخاب پرسنل"
          ? " (بدون حساب فعال)"
          : "")
      }
      value={
        multiple
          ? people.filter((p) => value.includes(p.id))
          : people.find((p) => p.id === value) || null
      }
      onChange={(_, v) => change(multiple ? v.map((p) => p.id) : v?.id || null)}
      renderInput={(params) => (
        <TextField {...params} size="small" label={label} />
      )}
    />
  );
}
function Identity({ info: i }) {
  return (
    <Box
      sx={{
        bgcolor: "action.hover",
        borderRadius: 2,
        p: 2,
        display: "grid",
        gap: 1,
        gridTemplateColumns: "repeat(auto-fit,minmax(min(100%,170px),1fr))",
      }}
    >
      {Object.entries({
        پرسنل: i.name,
        "کد پرسنلی": i.code,
        "نام پدر": i.father,
        "کد ملی": i.national,
        "تاریخ استخدام": i.hire,
        واحد: i.unit,
      })
        .filter(([, v]) => v !== undefined)
        .map(([k, v]) => (
          <Typography variant="body2" key={k}>
            {k}‌ ‌ <b>{v || "—"}</b>
          </Typography>
        ))}
    </Box>
  );
}

function StartCard({ open }) {
  const { status } = useAccessGateStatus();
  const gate = status?.blocked_features?.certificate_request;
  const [blocked, setBlocked] = useState(false);
  const [p, profile] = useState(null);
  const [error, setError] = useState("");
  useEffect(() => {
    let live = true;
    apiClient
      .get(api + "/profile")
      .then(({ data }) => live && profile(data))
      .catch((e) => live && setError(errorText(e)));
    return () => {
      live = false;
    };
  }, []);
  if (error) return <Alert severity="error">{error}</Alert>;
  if (!p) return <CircularProgress />;
  if (!p.enabled)
    return (
      <Alert severity="info">
        درخواست گواهی برای سایت شما در حال حاضر فعال نیست.
      </Alert>
    );
  return (
    <Card variant="outlined" sx={{ borderRadius: 3 }}>
      <CardContent>
        <Typography fontWeight={800} sx={{ overflowWrap: "anywhere" }}>
          {p.request_title || cardDefaults.request_title}
        </Typography>
        <Typography
          variant="body2"
          sx={{ mt: 1.5, whiteSpace: "pre-line", overflowWrap: "anywhere" }}
        >
          {p.request_guide || cardDefaults.request_guide}
        </Typography>
        <Button
          variant="contained"
          sx={{ mt: 2 }}
          onClick={() => (gate ? setBlocked(true) : open(p))}
        >
          ثبت درخواست گواهی
        </Button>
        <AccessGateDialog
          open={blocked && !!gate}
          gate={gate}
          count={
            gate === "pending_evaluations"
              ? status?.pending_evaluations
              : status?.unread_notices
          }
          byPeriod={status?.pending_by_period}
          onClose={() => setBlocked(false)}
        />
      </CardContent>
    </Card>
  );
}
function EditWithGate(props) {
  const { status } = useAccessGateStatus();
  const gate = status?.blocked_features?.certificate_request;
  if (gate)
    return (
      <AccessGateDialog
        open
        gate={gate}
        count={
          gate === "pending_evaluations"
            ? status.pending_evaluations
            : status.unread_notices
        }
        byPeriod={status.pending_by_period}
        onClose={props.close}
      />
    );
  return <RequestDialog {...props} />;
}

function ReturnReason({ r }) {
  const last =
    r?.state === "returned" &&
    [...r.history].reverse().find((e) => e.action === "return");
  return last ? (
    <Alert severity="warning" sx={{ mt: 1, overflowWrap: "anywhere" }}>
      دلیل بازگشت ‌{last.note}
      <br />
      {last.actor} · {formatDateTime(last.time)}
    </Alert>
  ) : null;
}
function submissionKey() {
  if (crypto.randomUUID) return crypto.randomUUID();
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  bytes[6] = (bytes[6] & 15) | 64;
  bytes[8] = (bytes[8] & 63) | 128;
  return Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
}
function RequestDialog({ request, close: exit, send, busy, people }) {
  const [submission] = useState(submissionKey);
  const proxy = request.edit?.proxy_edit;
  const [stale, setStale] = useState(false);
  const fullScreen = useMediaQuery("(max-width:600px)");
  const [eid, choose] = useState(proxy ? request.edit.subject_id : null);
  const initial = request.edit?.info;
  const [error, fail] = useState("");
  const [profile, setProfile] = useState(request.profile);
  const [f, setF] = useState(() =>
    Object.fromEntries(
      Object.keys(empty).map((k) => [k, initial?.[k] ?? empty[k]]),
    ),
  );
  const original = useRef(f);
  const dirty = JSON.stringify(f) !== JSON.stringify(original.current);
  function close() {
    if (
      !busy &&
      (!dirty || window.confirm("تغییرات فرم ذخیره نشده است. فرم بسته شود؟"))
    )
      exit();
  }
  useEffect(() => {
    if (request.profile || (request.manual && !eid)) return;
    let active = true;
    apiClient
      .get(api + "/profile", { params: { eid } })
      .then(({ data }) => active && setProfile(data))
      .catch((e) => active && fail(errorText(e)));
    return () => {
      active = false;
    };
  }, [request, eid]);
  async function submit(e) {
    e.preventDefault();
    if (!profile?.enabled || busy) return;
    fail("");
    try {
      await send({ ...f, father: profile.father || f.father }, eid, submission);
    } catch (ex) {
      if (initial && ex.response?.status === 409) setStale(true);
      fail(errorText(ex));
    }
  }
  const p = profile;
  const field = (key, label, max, required = true) => (
    <TextField
      size="small"
      required={required}
      label={label}
      inputProps={{ maxLength: max }}
      multiline={key === "reason"}
      minRows={key === "reason" ? 3 : undefined}
      value={f[key]}
      onChange={(e) => setF({ ...f, [key]: e.target.value })}
    />
  );
  const bank = f.kind === "deduction";

  return (
    <Dialog
      open
      fullWidth
      maxWidth="sm"
      fullScreen={fullScreen}
      onClose={busy ? undefined : close}
      PaperProps={{ component: "form", onSubmit: submit }}
    >
      <DialogTitle>
        {initial
          ? "اصلاح درخواست گواهی"
          : request.manual
            ? "ثبت دستی گواهی"
            : "درخواست گواهی جدید"}
      </DialogTitle>
      <DialogContent dividers>
        <Stack spacing={2}>
          <ReturnReason r={request.edit} />
          {stale && (
            <Alert severity="warning">
              پرونده تغییر کرده است. متن را کپی کنید و وضعیت تازه را دریافت
              کنید.<Button onClick={request.refresh}>دریافت وضعیت تازه</Button>
            </Alert>
          )}
          {request.manual && (
            <Person
              people={people}
              value={eid}
              label="انتخاب پرسنل"
              change={(id) => {
                if (
                  dirty &&
                  !window.confirm(
                    "با تغییر پرسنل، نوشته‌های فرم پاک می‌شود. ادامه می‌دهید؟",
                  )
                )
                  return;
                choose(id);
                setProfile(null);
                setF(empty);
                fail("");
              }}
            />
          )}
          {!p && !error && (!request.manual || eid) && <CircularProgress />}
          {p && !p.enabled && (
            <Alert severity="info">ثبت گواهی برای این سایت فعال نیست.</Alert>
          )}
          {p?.enabled && (
            <>
              {!initial && (
                <Box>
                  <Typography fontWeight={700} sx={{ mb: 1 }}>
                    نوع گواهی
                  </Typography>
                  <RadioGroup
                    value={f.kind}
                    onChange={(e) => setF({ ...f, kind: e.target.value })}
                  >
                    {Object.entries(kinds).map(([k, title]) => (
                      <Card key={k} variant="outlined" sx={{ mb: 1 }}>
                        <CardContent sx={{ py: 1, "&:last-child": { pb: 1 } }}>
                          <FormControlLabel
                            value={k}
                            control={<Radio />}
                            label={
                              <Typography fontWeight={700}>{title}</Typography>
                            }
                          />
                        </CardContent>
                      </Card>
                    ))}
                  </RadioGroup>
                </Box>
              )}
              {request.manual && <Identity info={p} />}
              {!p.father &&
                field("father", "نام پدر پرسنل برای این درخواست", 100)}
              {bank && (
                <Choice
                  label="نوع تسهیلات"
                  options={{
                    self:
                      request.manual || proxy ? "برای همین پرسنل" : "برای خودم",
                    other: "ضمانت شخص دیگر",
                  }}
                  value={f.guarantee ? "other" : "self"}
                  change={(v) => setF({ ...f, guarantee: v === "other" })}
                />
              )}
              {bank &&
                f.guarantee &&
                field("borrower", "نام و نام خانوادگی وام‌گیرنده", 150)}
              {field(
                "recipient",
                bank ? "نام بانک یا مؤسسه" : "جهت ارائه به",
                180,
              )}
              {bank && field("branch", "کد شعبه (اختیاری)", 30, false)}
              {field("reason", "توضیحات درخواست", 1500)}
            </>
          )}
          {error && <Alert severity="error">{error}</Alert>}
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button disabled={busy} onClick={close}>
          انصراف
        </Button>
        <Button
          type="submit"
          variant="contained"
          disabled={busy || stale || !p?.enabled}
        >
          {initial ? "ارسال مجدد" : "ثبت درخواست"}
        </Button>
      </DialogActions>
    </Dialog>
  );
}
function Settings({ sid, sites, people, save, busy }) {
  const [p, set] = useState(null),
    [err, error] = useState("");
  useEffect(() => {
    apiClient
      .get(api + "/settings/" + sid)
      .then((r) => set({ ...cardDefaults, ...r.data }))
      .catch((e) => error(errorText(e)));
  }, [sid]);
  if (err) return <Alert severity="error">{err}</Alert>;
  if (!p) return <LinearProgress />;
  const update = (patch) => set({ ...p, ...patch });
  const movable = p.steps.filter((k) => ["unit", "manager"].includes(k));
  function move(i, d) {
    const a = [...movable];
    a.splice(i + d, 0, ...a.splice(i, 1));
    update({ steps: [...a, ...p.steps.filter((k) => !movable.includes(k))] });
  }
  return (
    <Stack spacing={2.5} sx={{ maxWidth: 720 }}>
      <FormControlLabel
        control={
          <Switch
            checked={p.enabled}
            onChange={(e) => update({ enabled: e.target.checked })}
          />
        }
        label="درخواست گواهی برای پرسنل این سایت فعال باشد"
      />
      <Person
        multiple
        label="مسئولان منابع انسانی و صدور"
        people={people}
        value={p.hr}
        change={(hr) => update({ hr })}
      />
      <Person
        label="مدیر سایت"
        people={people}
        value={p.manager}
        change={(manager) => update({ manager })}
      />
      <Typography fontWeight="bold">ترتیب تأییدها برای هر دو گواهی</Typography>
      <Typography variant="body2" color="text.secondary">
        پس از تأییدهای فعال سرپرست و مدیر سایت، منابع انسانی در یک اقدام درخواست
        را تأیید و گواهی را صادر می‌کند یا به دفتر مرکزی ارجاع می‌دهد.
      </Typography>
      {[
        ...movable,
        ...["unit", "manager"].filter((k) => !p.steps.includes(k)),
        "hq",
        ...(p.steps.includes("hq") &&
        [p.employment, p.deduction].includes("required")
          ? ["hr"]
          : []),
      ].map((k, i) => (
        <Stack direction="row" alignItems="center" key={k}>
          <FormControlLabel
            sx={{ flex: 1 }}
            label={
              k === "hr"
                ? "تأیید و ارجاع توسط منابع انسانی مبدأ در حالت اجباری"
                : k === "hq"
                  ? "امکان ارجاع به دفتر مرکزی"
                  : stageNames({
                      site_name: sites.find((x) => x.id === sid)?.name,
                    })[k]
            }
            control={
              <Switch
                checked={p.steps.includes(k)}
                onChange={(e) =>
                  update({
                    steps: e.target.checked
                      ? [...p.steps, k]
                      : p.steps.filter((x) => x !== k),
                  })
                }
              />
            }
          />
          {i < movable.length && (
            <>
              <Button disabled={!i} onClick={() => move(i, -1)}>
                بالا
              </Button>
              <Button
                disabled={i === movable.length - 1}
                onClick={() => move(i, 1)}
              >
                پایین
              </Button>
            </>
          )}
        </Stack>
      ))}
      {p.steps.includes("hq") && (
        <>
          <Choice
            label="سایت دفتر مرکزی"
            value={p.destination}
            options={Object.fromEntries(
              sites.filter((s) => s.id !== sid).map((s) => [s.id, s.name]),
            )}
            change={(v) => update({ destination: Number(v) })}
          />
          {Object.entries(kinds).map(([k, t]) => (
            <Choice
              key={k}
              label={"ارجاع " + t}
              value={p[k]}
              options={{
                off: "غیرفعال",
                optional: "اختیاری در مرحله صدور",
                required: "اجباری",
              }}
              change={(v) => update({ [k]: v })}
            />
          ))}
          <Alert severity="info">
            در حالت اختیاری، منابع انسانی مبدأ می‌تواند گواهی را صادر کند یا به
            دفتر مرکزی ارجاع دهد. در حالت اجباری فقط دفتر مرکزی صادر می‌کند. اگر
            تأیید مبدأ غیرفعال باشد یا تنها مسئول مبدأ خود متقاضی باشد، درخواست
            پس از تأییدهای مدیریتی مستقیم به دفتر مرکزی می‌رود.
          </Alert>
        </>
      )}
      {!p.steps.includes("hq") &&
        (p.employment !== "off" || p.deduction !== "off") && (
          <Alert severity="warning">
            با ذخیره، ارجاع به دفتر مرکزی برای هر دو نوع گواهی غیرفعال می‌شود.
          </Alert>
        )}
      <Stack spacing={2}>
        <Typography fontWeight="bold">کارت «درخواست‌های من»</Typography>
        <TextField
          label="عنوان کارت"
          required
          fullWidth
          value={p.request_title}
          inputProps={{ maxLength: 120 }}
          onChange={(e) => update({ request_title: e.target.value })}
          error={!p.request_title.trim()}
          helperText={!p.request_title.trim() && "عنوان را وارد کنید."}
        />
        <TextField
          label="متن راهنمای زیر عنوان"
          required
          fullWidth
          multiline
          minRows={2}
          maxRows={8}
          inputProps={{ maxLength: 1000 }}
          value={p.request_guide}
          onChange={(e) => update({ request_guide: e.target.value })}
          error={!p.request_guide.trim()}
          helperText={!p.request_guide.trim() && "متن راهنما را وارد کنید."}
        />
        <Button
          sx={{ alignSelf: "flex-start" }}
          onClick={() => update(cardDefaults)}
          disabled={busy}
        >
          بازگرداندن عنوان و متن پیش‌فرض
        </Button>
      </Stack>
      <Button
        disabled={busy || !p.request_title.trim() || !p.request_guide.trim()}
        variant="contained"
        onClick={() => {
          if (p.steps.includes("hq")) return save(p);
          if (
            (p.employment === "off" && p.deduction === "off") ||
            window.confirm("ارجاع دفتر مرکزی برای هر دو گواهی غیرفعال شود؟")
          ) {
            const next = { ...p, employment: "off", deduction: "off" };
            save(next).then((ok) => {
              if (ok) set(next);
            });
          }
        }}
      >
        ذخیره تنظیمات
      </Button>
    </Stack>
  );
}

function MessageTab({ sid, onDirty }) {
  const url = api + "/settings/" + sid + "/notification-templates";
  const load = useCallback(async () => (await apiClient.get(url)).data, [url]);
  const save = useCallback(
    async (texts) => (await apiClient.put(url, texts)).data,
    [url],
  );
  return (
    <NotificationTemplatesEditor
      grouped
      onDirty={onDirty}
      load={load}
      save={save}
      example="{name}"
    />
  );
}

function stageNames(r) {
  const hr = "منابع انسانی " + (r.site_name || "مبدأ");
  return {
    ...steps,
    hr,
    issue:
      (r.state === "pending" && r.refer
        ? "تأیید و صدور یا ارجاع توسط "
        : "تأیید و صدور نهایی توسط ") + hr,
    issueHQ: "تأیید و صدور نهایی در دفتر مرکزی",
    receive: "دریافت نسخه فیزیکی توسط " + hr,
    delivery: "تحویل توسط " + hr,
    voidReview: "بررسی ابطال توسط " + hr,
  };
}
function present(r) {
  const names = {
    ...stageNames(r),
    submit: "ثبت درخواست",
    approval: "تأیید",
    refer: "ارجاع به دفتر مرکزی",
  };
  const status = {
    pending: "in_review",
    transit: "in_review",
    void_pending: "in_review",
    withdrawn: "rejected",
    voided: "rejected",
    returned: "rejected",
    issued: "approved",
    delivered: "paid",
    rejected: "rejected",
  };
  return {
    status: r.commitment === "void" ? "rejected" : status[r.state],
    status_label:
      r.commitment === "void"
        ? "باطل شده"
        : r.redirectable
          ? "نیازمند ارجاع به سایت مبدأ"
          : r.state === "pending"
            ? r.mandatory_referral
              ? "در انتظار تأیید و ارجاع به دفتر مرکزی"
              : "در انتظار " +
                (["issue", "issueHQ"].includes(r.step) ? "" : "تأیید ") +
                names[r.step]
            : r.state === "transit" || r.state === "void_pending"
              ? "در انتظار " + names[r.step]
              : labels[r.state],
    events: r.history.map((h) => ({ ...h, created_at: h.time })),
    steps: r.progress.map(({ role, state, person, decision }, idx) => ({
      person,
      key: role + idx,
      label:
        (role === "hr" && r.mandatory_referral && state === "current"
          ? "تأیید و ارجاع به دفتر مرکزی توسط " + names.hr
          : names[role] || role) +
        (decision === "reject"
          ? " · رد شد"
          : decision === "return"
            ? " · برگشت برای اصلاح"
            : ""),
      state,
    })),
  };
}
const actionLabels = {
  ...labels,
  issue: "تأیید و صدور نهایی",
  refer: "تأیید و ارجاع به دفتر مرکزی",
  active: "ثبت تعهد",
  settled: "ثبت تسویه",
  deliver: "ثبت تحویل به پرسنل",
};
function consequence({ r, k }) {
  return {
    withdraw:
      "این درخواست از فهرست شما و کارتابل مسئولان حذف می‌شود. سابقه مدیریتی می‌ماند.",
    receive:
      "نسخهٔ فیزیکی به " +
      stageNames(r).hr +
      " رسیده است. پیام آمادهٔ تحویل برای متقاضی ثبت می‌شود.",
    issue:
      r.step === "issueHQ"
        ? "فقط مسئول دریافت در مبدأ مطلع می‌شود. نسخه کاغذی را به مبدأ بفرستید."
        : "پیام آمادهٔ تحویل برای متقاضی ثبت می‌شود.",
    deliver: "فقط در صورت تحویل اصل گواهی به خود پرسنل تأیید کنید.",
    reject: "پرونده بسته می‌شود.",
    return: "متقاضی می‌تواند همین درخواست را اصلاح کند.",
    request_void: "تا بررسی ابطال، ادامهٔ گردش متوقف می‌شود.",
    approve_void: "گواهی باطل و گردش بسته می‌شود.",
    deny_void: "پرونده به وضعیت پیشین برمی‌گردد.",
    void: "گواهی باطل می‌شود.",
    transfer: "مسئولیت‌های باقی‌مانده در همین درخواست منتقل می‌شوند.",
    refer: "صدور به دفتر مرکزی واگذار می‌شود.",
  }[k];
}
function actionAllowed(r, d) {
  if (!r) return false;
  const k = d.k;
  if (k === "withdraw") return r.mine && r.withdrawable;
  if (k === "request_void")
    return r.mine && ["pending", "returned"].includes(r.state) && r.voidable;
  if (k === "transfer") return !!r.assigned?.[d.old] && !r.mine;
  if (k === "redirect") return r.redirectable && !r.mine;
  if (["active", "settled", "void"].includes(k))
    return !r.mine && r.state === d.r.state && r.commitment === d.r.commitment;
  return (
    r.can &&
    r.state === d.r.state &&
    r.step === d.r.step &&
    (k !== "approve_void" || r.can_approve_void !== false) &&
    (k !== "refer" || r.refer || r.mandatory_referral)
  );
}
const eventLabel = (e) =>
  (e.combined ? actionLabels : labels)[e.action] || "به‌روزرسانی درخواست";
function RequestCard({
  r,
  personal,
  detail,
  admin,
  openDetail,
  edit,
  decide,
  busy,
  past,
}) {
  const vertical = useMediaQuery("(max-width:600px)");
  const compact = admin && !detail;
  const item = present(r),
    i = r.info;
  const issuing = ["issue", "issueHQ"].includes(r.step);
  const [expanded, toggle] = useState(false);
  const own = personal || r.mine;
  const showFlow = detail || expanded;
  const toggleCard = () => (admin ? openDetail(r) : toggle((x) => !x));
  if (own)
    item.events = item.events.map((h) =>
      ["submit", "resubmit", "request_void"].includes(h.action)
        ? { ...h, actor: "" }
        : h,
    );
  const action = (k, variant = "contained", color = "primary") => (
    <Button
      size="small"
      variant={variant}
      color={color}
      disabled={busy}
      onClick={() => decide({ r, k })}
    >
      {actionLabels[k]}
    </Button>
  );

  return (
    <Card
      variant="outlined"
      sx={{
        borderRadius: 3,
        containerType: "inline-size",
        "& .MuiChip-colorWarning": { bgcolor: "#854509", color: "#fff" },
      }}
    >
      <CardContent sx={{ overflowWrap: "anywhere", "&:last-child": { pb: 2 } }}>
        <Box
          {...(!detail
            ? {
                role: "button",
                tabIndex: 0,
                "aria-expanded": !!showFlow,
                onClick: toggleCard,
                onKeyDown: (e) => {
                  if (e.key === "Enter" || e.key === " ") {
                    e.preventDefault();
                    toggleCard();
                  }
                },
              }
            : {})}
          sx={{
            cursor: detail ? "default" : "pointer",
            "&:focus-visible": {
              outline: "2px solid",
              outlineColor: "primary.main",
            },
          }}
        >
          <Box
            sx={{
              display: "grid",
              gridTemplateColumns: "minmax(0, 1fr) minmax(0, 1fr)",
              "@container (max-width: 520px)": {
                gridTemplateColumns: "1fr",
                "& > :last-child": { alignItems: "flex-start" },
              },
              gap: 1,
            }}
          >
            <Box>
              <Typography fontWeight={800}>{kinds[i.kind]}</Typography>
              <Typography variant="caption" color="text.secondary">
                {formatDateTime(r.created)}
              </Typography>
            </Box>
            <Box
              sx={{
                display: "flex",
                flexDirection: "column",
                alignItems: "flex-end",
                gap: 0.5,
                "& .MuiChip-root": {
                  height: "auto",
                  minHeight: 24,
                  maxWidth: "100%",
                },
                "& .MuiChip-label": {
                  whiteSpace: "normal",
                  textAlign: "center",
                  py: 0.25,
                },
              }}
            >
              <LoanStatusChip item={item} />
            </Box>
          </Box>

          <Typography variant="body2" sx={{ mt: 1 }}>
            جهت ارائه به: <bdi dir="auto">{i.recipient}</bdi>
          </Typography>
          <Typography
            variant="body2"
            color="text.secondary"
            sx={{ mt: 0.5, whiteSpace: "pre-wrap" }}
          >
            توضیحات: {i.reason}
          </Typography>
          {i.kind === "deduction" && (
            <Typography variant="body2">
              {i.guarantee ? "ضمانت " + i.borrower : "برای خود"}{" "}
              {i.branch && " · کد شعبه " + i.branch}{" "}
              {r.commitment &&
                r.commitment !== "void" &&
                " · " + labels[r.commitment]}
            </Typography>
          )}
          {!own && !detail && (
            <Typography variant="body2" sx={{ mt: 1 }}>
              {i.name} (<bdi>{i.code}</bdi>)
            </Typography>
          )}
          {i.issued && (
            <Typography variant="caption">
              تاریخ صدور{" "}
              <bdi dir="ltr">
                {String(i.issued).replace(/[0-9]/g, (x) => fa(Number(x)))}
              </bdi>
            </Typography>
          )}
          <ReturnReason r={r} />
          {r.orphan && (
            <Alert severity="warning">
              مسئول فعال ندارد. از جزئیات، مسئول تعیین کنید.
            </Alert>
          )}
          {own && r.state === "transit" && (
            <Alert severity="info">
              در حال انتقال به {stageNames(r).hr}، هنوز برای دریافت مراجعه
              نکنید.
            </Alert>
          )}
          {own &&
            r.state === "issued" &&
            !r.redirectable &&
            r.commitment !== "void" && (
              <Typography variant="body2">
                برای دریافت به {stageNames(r).hr} مراجعه کنید.
              </Typography>
            )}
          {!detail && (
            <Stack
              direction="row"
              alignItems="center"
              sx={{
                mt: 1,
                pt: 1,
                borderTop: 1,
                borderColor: "divider",
                color: "primary.main",
              }}
            >
              <ExpandMore
                sx={{ transform: showFlow ? "rotate(180deg)" : "none" }}
              />
              <Typography variant="body2">
                {admin ? "جزئیات و اقدام" : "گردش درخواست"}
              </Typography>
            </Stack>
          )}
        </Box>
        {showFlow && !own && (
          <Box sx={{ mt: 1 }}>
            <Identity
              info={detail ? i : { ...i, name: undefined, code: undefined }}
            />
          </Box>
        )}
        {!!r.active && (
          <Alert severity="warning" sx={{ mt: 1 }}>
            تعهدات فعال ثبت‌شده در این سایت‌ {fa(r.active)}
          </Alert>
        )}
        {showFlow && (
          <>
            <LoanSteps item={item} vertical={vertical} />
            <LoanHistory item={item} labelFor={eventLabel} />
          </>
        )}
        {r.state === "void_pending" && r.can && !showFlow && (
          <Alert severity="warning">
            دلیل ابطال ‌
            {
              [...r.history].reverse().find((x) => x.action === "request_void")
                ?.note
            }
          </Alert>
        )}
        <Stack
          direction="row"
          flexWrap="wrap"
          useFlexGap
          spacing={1}
          sx={{ mt: 1.5 }}
        >
          {!compact &&
            !past &&
            (r.mine || r.proxy_edit) &&
            r.state === "returned" && (
              <Button size="small" variant="contained" onClick={() => edit(r)}>
                {r.proxy_edit ? "اصلاح ثبت دستی" : "اصلاح درخواست"}
              </Button>
            )}
          {!compact && r.can && r.state === "pending" && (
            <>
              {action(
                r.mandatory_referral ? "refer" : issuing ? "issue" : "approve",
              )}
              {!own && action("reject", "outlined", "error")}
              {!own && action("return", "outlined", "warning")}
              {r.refer && !r.mandatory_referral && action("refer", "outlined")}
            </>
          )}
          {own &&
            !admin &&
            !past &&
            r.withdrawable &&
            action("withdraw", "outlined", "error")}
          {own &&
            !admin &&
            !past &&
            ["pending", "returned"].includes(r.state) &&
            r.voidable &&
            action("request_void", "outlined", "warning")}
          {!compact && r.can && r.state === "void_pending" && (
            <>
              {r.can_approve_void !== false &&
                action("approve_void", "contained", "error")}
              {action("deny_void", "outlined")}
            </>
          )}
          {!compact && r.can && r.state === "transit" && action("receive")}
          {admin && detail && !own && r.redirectable && action("redirect")}
          {!compact &&
            r.can &&
            r.state === "issued" &&
            !r.redirectable &&
            action("deliver")}
          {admin &&
            detail &&
            !own &&
            i.kind === "deduction" &&
            !r.redirectable &&
            ["issued", "delivered"].includes(r.state) && (
              <>
                {!r.commitment && action("active")}
                {r.state === "delivered" &&
                  r.commitment === "active" &&
                  action("settled")}
                {(!r.commitment || r.commitment === "active") &&
                  action("void", "outlined", "error")}
              </>
            )}
        </Stack>
        {admin && detail && !own && !!Object.keys(r.assigned || {}).length && (
          <Transfer r={r} decide={decide} />
        )}
      </CardContent>
    </Card>
  );
}
function Transfer({ r, decide }) {
  const [old, from] = useState(null),
    [next, to] = useState(null);
  const [choices, setChoices] = useState([]);
  const [problem, setProblem] = useState("");
  useEffect(() => {
    let live = true;
    const site = r.assigned?.[old]?.site;
    setChoices([]);
    setProblem("");
    if (site)
      apiClient
        .get(api + "/people/" + site)
        .then((res) => {
          if (live) setChoices(res.data);
        })
        .catch((e) => {
          if (live) setProblem(errorText(e));
        });
    return () => {
      live = false;
    };
  }, [old, r.assigned]);
  return (
    <Accordion>
      <AccordionSummary>
        {r.orphan ? "تعیین مسئول" : "جایگزینی مسئول در این درخواست"} ▾
      </AccordionSummary>
      <AccordionDetails>
        <Stack spacing={2}>
          <Alert severity="info">
            اگر مسئولی تغییر کرده، ابتدا نام قبلی و سپس جایگزین فعال همان سایت
            را انتخاب کنید. فقط مسئولیت‌های باقی‌مانده این پرونده منتقل می‌شوند.
            تصمیم‌های قبلی و تنظیمات درخواست‌های جدید تغییر نمی‌کنند.
          </Alert>
          <Choice
            label="مسئول فعلی یا مرحله بعد"
            options={Object.fromEntries(
              Object.entries(r.assigned).map(([id, e]) => [
                id,
                e.name +
                  " · " +
                  (e.roles || []).map((k) => stageNames(r)[k]).join("، "),
              ]),
            )}
            value={old}
            change={(v) => {
              to(null);
              from(Number(v));
            }}
          />
          {problem && <Alert severity="warning">{problem}</Alert>}
          <Person
            people={choices.filter(
              (e) =>
                e.id !== old && e.id !== r.subject_id && e.assignable !== false,
            )}
            label="جایگزین"
            value={next}
            change={to}
          />
          <Button
            disabled={!next || !old || next === old}
            onClick={() => decide({ r, k: "transfer", old, new: next })}
          >
            انتقال مسئول
          </Button>
        </Stack>
      </AccordionDetails>
    </Accordion>
  );
}
function AdminTable({ items, openDetail }) {
  return (
    <Box sx={{ overflowX: "auto" }}>
      <Table
        size="small"
        sx={{
          tableLayout: "fixed",
          "& td,& th": {
            overflowWrap: "anywhere",
            whiteSpace: "normal !important",
            px: 1,
          },
          "& .MuiChip-root": { height: "auto", maxWidth: "100%" },
          "& .MuiChip-label": { whiteSpace: "normal", py: 0.5 },
          "& .MuiChip-colorWarning": { bgcolor: "#854509", color: "#fff" },
        }}
      >
        <TableHead>
          <TableRow>
            {[
              "پرسنل",
              "واحد",
              "نوع گواهی",
              "جهت ارائه به",
              "تاریخ ثبت",
              "وضعیت",

              "",
            ].map((t) => (
              <TableCell key={t}>{t}</TableCell>
            ))}
          </TableRow>
        </TableHead>
        <TableBody>
          {items.map((r) => (
            <TableRow key={r.id} hover>
              <TableCell sx={{ whiteSpace: "nowrap" }}>
                {r.info.name} (<bdi>{r.info.code}</bdi>)
              </TableCell>
              <TableCell>{r.info.unit || "—"}</TableCell>
              <TableCell>{kinds[r.info.kind]}</TableCell>
              <TableCell sx={{ overflowWrap: "anywhere", maxWidth: 220 }}>
                <bdi>{r.info.recipient}</bdi>
              </TableCell>
              <TableCell sx={{ whiteSpace: "nowrap" }}>
                {formatDateTime(r.created)}
              </TableCell>
              <TableCell>
                <LoanStatusChip item={present(r)} />
                {r.orphan && (
                  <Typography color="error">نیازمند تعیین مسئول</Typography>
                )}
              </TableCell>

              <TableCell>
                <Button size="small" onClick={() => openDetail(r)}>
                  جزئیات و اقدام
                </Button>
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </Box>
  );
}

export default function CertificatesPage({ admin = false }) {
  const [params, setParams] = useSearchParams();
  const id = admin ? undefined : Number(params.get("id")) || undefined;
  const [sites, setSites] = useState(null),
    [sid, site] = useState(null),
    [people, list] = useState([]),
    [adminTab, tab] = useState("admin");
  const [inbox, count] = useState({}),
    [data, rows] = useState(null),
    [page, go] = useState(1),
    [query, search] = useState(""),
    [q, filter] = useState("");
  const [error, setError] = useState(""),
    [busy, lock] = useState(false),
    [revision, reload] = useState(0);
  const [request, setRequest] = useState(null),
    [decision, decide] = useState(null),
    [result, show] = useState(null),
    [detail, openDetail] = useState(null);
  const small = useMediaQuery("(max-width:600px)");
  const [dirty, onDirty] = useState(false);
  useEffect(() => {
    if (!dirty) return;
    const warn = (e) => {
      e.preventDefault();
      e.returnValue = "";
    };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirty]);
  const [status, setStatus] = useState(""),
    [kind, setKind] = useState("");
  const [listError, setListError] = useState(""),
    [listRetry, retryList] = useState(0);
  const [countError, countFail] = useState(false),
    [countRetry, retryCount] = useState(0);
  const [cards, setCards] = useState(true);
  const container = useRef(null);
  useEffect(() => {
    if (!admin || !container.current || !window.ResizeObserver) return;
    const obs = new ResizeObserver(([e]) =>
      setCards(e.contentRect.width < 960),
    );
    obs.observe(container.current);
    return () => obs.disconnect();
  }, [admin]);
  function mayLeave() {
    return (
      !dirty ||
      window.confirm("متن اعلان‌ها ذخیره نشده است. تغییرات کنار گذاشته شود؟")
    );
  }
  const s = sites?.find((x) => x.id === sid);
  const allowed = sites?.filter((x) => x.manage || x.settings);
  const view = admin
    ? adminTab
    : id
      ? "mine"
      : params.get("tab") === "inbox"
        ? params.get("section") === "past"
          ? "past"
          : "inbox"
        : "mine";
  const work = !admin && !id && ["past", "inbox"].includes(view);
  const mine = !admin && !id && view === "mine";
  const fail = (e) => setError(errorText(e));
  function change(v, force = false) {
    if (admin && v === view && !force && dirty) return;
    if (!force && !mayLeave()) return;
    onDirty(false);
    setStatus("");
    setKind("");
    go(1);
    filter("");
    search("");
    setError("");
    openDetail(null);
    setRequest(null);
    if (admin) tab(v);
    else
      setParams(
        v === "mine"
          ? {}
          : { tab: "inbox", ...(v === "past" ? { section: "past" } : {}) },
      );
  }
  useEffect(() => {
    if (!admin) return;
    let live = true;
    apiClient
      .get(api + "/sites")
      .then(({ data }) => {
        if (!live) return;
        setSites(data);
        const first = data.find((x) => x.manage || x.settings);
        if (first) {
          site(first.id);
          tab(first.manage ? "admin" : "settings");
        }
      })
      .catch(fail);
    return () => {
      live = false;
    };
  }, [admin]);
  useEffect(() => {
    if (!sid || !admin) return;
    let live = true;
    apiClient
      .get(api + "/people/" + sid)
      .then((r) => live && list(r.data))
      .catch(fail);
    return () => {
      live = false;
    };
  }, [sid, admin]);
  useEffect(() => {
    if (admin) return;
    let active = true;
    apiClient
      .get(api + "/count")
      .then((r) => {
        if (active) {
          count(r.data);
          countFail(false);
        }
      })
      .catch(() => active && countFail(true));
    return () => {
      active = false;
    };
  }, [admin, revision, countRetry]);
  useEffect(() => {
    let live = true;
    rows(null);
    setListError("");
    if (work || view === "settings" || view === "notify" || (admin && !sid))
      return;
    apiClient
      .get(api, {
        params: {
          view,
          sid: sid || undefined,
          id,
          page,
          q,
          kind: kind || undefined,
          status: status || undefined,
        },
      })
      .then(({ data }) => {
        if (!live) return;
        if (page > 1 && !data.items.length) {
          go(
            Math.max(
              1,
              Math.min(page - 1, Math.ceil(data.total / data.page_size) || 1),
            ),
          );
          return;
        }
        rows(data);
      })
      .catch((e) => {
        if (live) setListError(errorText(e));
      });
    return () => {
      live = false;
    };
  }, [work, id, view, page, sid, q, revision, admin, status, kind, listRetry]);
  async function write(fn, text, after) {
    if (busy) return;
    lock(true);
    try {
      await fn();
      after?.();
      setRequest(null);
      decide(null);
      openDetail(null);
      setError("");
      show({ severity: "success", text });
      reload((x) => x + 1);
      return true;
    } finally {
      lock(false);
    }
  }
  const FormDialog =
    request?.edit && !request.edit.proxy_edit ? EditWithGate : RequestDialog;
  const props = {
    admin,
    busy,
    past: view === "past",
    openDetail,
    decide,
    edit: (r) =>
      setRequest({
        edit: r,
        refresh: () => {
          if (window.confirm("فرم بسته و وضعیت جدید دریافت شود؟")) {
            setRequest(null);
            openDetail(null);
            retryList((v) => v + 1);
          }
        },
      }),
  };
  function send(form, eid, submission) {
    const edit = request.edit;
    return write(
      () =>
        edit
          ? apiClient.post(api + "/" + edit.id + "/action", {
              version: edit.version,
              action: "resubmit",
              form,
            })
          : apiClient.post(api, form, {
              params: { eid: eid || undefined, submission },
            }),
      "درخواست گواهی ثبت شد.",
      () => {
        if (!edit || id) change(admin ? "admin" : "mine");
      },
    );
  }
  function confirm(note) {
    const { r, k, ...fields } = decision;
    return write(
      () =>
        apiClient.post(api + "/" + r.id + "/action", {
          version: r.version,
          action: k,
          note,
          ...fields,
        }),
      {
        withdraw: "درخواست از فهرست شما حذف شد.",
        receive: "دریافت ثبت شد و پیام آمادگی در صف قرار گرفت.",
        deliver: "تحویل به پرسنل ثبت شد.",
        issue: "گواهی تأیید و صادر شد.",
        refer: "درخواست تأیید و به دفتر مرکزی ارجاع شد.",
      }[k] || actionLabels[k] + " ثبت شد.",
      () => {
        if (id) change(r.mine ? "mine" : "past");
        else if (view === "inbox" && data?.items.length === 1 && page > 1)
          go(page - 1);
      },
    );
  }
  async function refreshDecision() {
    const { r } = decision;
    const res = await apiClient.get(api, {
      params: {
        id: r.id,
        view: admin ? "admin" : "mine",
        sid: admin ? sid : undefined,
      },
    });
    const fresh = res.data.items[0];
    openDetail(null);
    reload((x) => x + 1);
    if (!actionAllowed(fresh, decision)) return false;
    decide({ ...decision, r: fresh });
    return true;
  }
  const tabs = admin
    ? [
        ...(s?.manage
          ? [
              {
                key: "admin",
                label: small ? "درخواست‌ها" : "درخواست‌ها و تعهدات",
              },
            ]
          : []),
        ...(s?.settings
          ? [
              { key: "settings", label: "تنظیمات" },
              { key: "notify", label: "متن اعلان‌ها" },
            ]
          : []),
      ]
    : [
        { key: "mine", label: "درخواست‌های من" },
        ...(inbox.can_approve || inbox.count || inbox.history || view !== "mine"
          ? [
              {
                key: "inbox",
                label: inbox.count
                  ? "کارتابل (" + fa(inbox.count) + ")"
                  : "کارتابل",
              },
            ]
          : []),
      ];
  return (
    <Box
      ref={container}
      sx={admin ? { minWidth: 0 } : { maxWidth: work ? 1320 : 900, mx: "auto" }}
    >
      {!admin && <BackLink to="/requests" label="بازگشت به کارتابل درخواست" />}
      <Typography variant="h5" fontWeight={700} sx={{ mb: 2 }}>
        {admin ? "مدیریت گواهی‌ها" : "درخواست گواهی"}
      </Typography>
      {admin && allowed?.length > 1 && (
        <TextField
          select
          size="small"
          label="سایت"
          value={sid ?? ""}
          onChange={(e) => {
            const n = Number(e.target.value);
            if (n === sid || !mayLeave()) return;
            site(n);
            list([]);
            change(
              sites.find((x) => x.id === n).manage ? "admin" : "settings",
              true,
            );
          }}
          sx={{ minWidth: 220, mb: 2 }}
        >
          {allowed.map((x) => (
            <MenuItem key={x.id} value={x.id}>
              {x.name}
            </MenuItem>
          ))}
        </TextField>
      )}
      {admin && allowed?.length === 0 && (
        <Alert severity="info">
          سایتی برای مدیریت گواهی در دسترس شما نیست.
        </Alert>
      )}
      {id ? (
        <Button
          sx={{ mb: 2 }}
          onClick={() => {
            const r = data?.items[0];
            change(r?.can ? "inbox" : r?.acted && !r.mine ? "past" : "mine");
          }}
        >
          بازگشت به درخواست‌ها
        </Button>
      ) : (
        <PillTabs
          sx={{
            "& button": {
              minWidth: 0,
              px: 0.25,
              whiteSpace: "normal",
              lineHeight: 1.35,
            },
          }}
          tabs={tabs}
          value={view === "past" ? "inbox" : view}
          onChange={change}
        />
      )}
      {countError && (
        <Alert
          severity="warning"
          action={
            <Button onClick={() => retryCount((x) => x + 1)}>تلاش مجدد</Button>
          }
        >
          دریافت وضعیت کارتابل ناموفق بود.
        </Alert>
      )}
      {error && (
        <Alert severity="error" sx={{ mb: 2 }}>
          {error}
        </Alert>
      )}
      {view === "notify" && s?.settings ? (
        <MessageTab key={sid} sid={sid} onDirty={onDirty} />
      ) : view === "settings" && s?.settings ? (
        <Settings
          key={sid}
          {...{ sid, people, sites, busy }}
          save={(p) =>
            write(
              () => apiClient.put(api + "/settings/" + sid, p),
              "تنظیمات ذخیره شد.",
            ).catch(fail)
          }
        />
      ) : (
        <Stack spacing={2}>
          {mine && <StartCard open={(profile) => setRequest({ profile })} />}
          {mine && data && (
            <Typography variant="subtitle1" fontWeight={700}>
              درخواست‌های من ({fa(data.total)})
            </Typography>
          )}
          {!admin && !mine && !id && (
            <PillTabs
              tabs={[
                {
                  key: "inbox",
                  label: inbox.count
                    ? "در انتظار تأیید (" + fa(inbox.count) + ")"
                    : "در انتظار تأیید",
                },
                { key: "past", label: "سوابق اقدام" },
              ]}
              value={view}
              onChange={change}
            />
          )}
          {work ? (
            <CertificateWorklist
              key={view}
              view={view}
              revision={revision}
              busy={busy}
              labels={labels}
              kinds={kinds}
              errorText={errorText}
              renderDetail={(r) => (
                <RequestCard {...props} detail r={r} personal={r.mine} />
              )}
              onSuccess={(n) => {
                show({
                  severity: "success",
                  text: fa(n) + " درخواست تأیید شد.",
                });
                reload((x) => x + 1);
              }}
            />
          ) : (
            <>
              {admin && s?.manage && (
                <Stack
                  component="form"
                  onSubmit={(e) => {
                    e.preventDefault();
                    go(1);
                    filter(query);
                  }}
                  direction="row"
                  flexWrap="wrap"
                  alignItems="center"
                  gap={1}
                >
                  <TextField
                    size="small"
                    label="نام یا کد پرسنلی"
                    value={query}
                    onChange={(e) => search(e.target.value)}
                    sx={{
                      minWidth: 180,
                      flex: small ? "1 1 100%" : "0 1 auto",
                    }}
                  />
                  <TextField
                    select
                    size="small"
                    sx={{
                      minWidth: 155,
                      flex: small ? "1 1 100%" : "0 1 auto",
                    }}
                    label="وضعیت"
                    value={status}
                    onChange={(e) => {
                      go(1);
                      setStatus(e.target.value);
                    }}
                  >
                    {Object.entries({
                      "": "همه",
                      pending: "در انتظار تأیید",
                      issue: "در انتظار صدور",
                      transit: "منتظر دریافت",
                      issued: "آماده تحویل",
                      returned: "نیازمند اصلاح",
                      void_pending: "درخواست ابطال",
                      closed: "پایان‌یافته",
                    }).map(([v, t]) => (
                      <MenuItem key={v} value={v}>
                        {t}
                      </MenuItem>
                    ))}
                  </TextField>
                  <TextField
                    select
                    size="small"
                    sx={{
                      minWidth: 155,
                      flex: small ? "1 1 100%" : "0 1 auto",
                    }}
                    label="نوع گواهی"
                    value={kind}
                    onChange={(e) => {
                      go(1);
                      setKind(e.target.value);
                    }}
                  >
                    {Object.entries({ "": "همه", ...kinds }).map(([v, t]) => (
                      <MenuItem key={v} value={v}>
                        {t}
                      </MenuItem>
                    ))}
                  </TextField>
                  <Button type="submit" variant="outlined">
                    جست‌وجو
                  </Button>
                  <Box sx={{ flex: 1 }} />
                  <Button
                    variant="contained"
                    onClick={() => setRequest({ manual: true })}
                  >
                    ثبت دستی گواهی
                  </Button>
                </Stack>
              )}
              {listError && (
                <Alert
                  severity="error"
                  action={
                    <Button onClick={() => retryList((x) => x + 1)}>
                      تلاش مجدد
                    </Button>
                  }
                >
                  {listError}
                </Alert>
              )}
              {!data && !listError && !error && (!admin || !sites || sid) && (
                <CircularProgress />
              )}
              {data && !data.items.length && (
                <Alert severity="info">
                  {mine
                    ? "هنوز درخواستی ثبت نشده است."
                    : view === "inbox"
                      ? "درخواستی در انتظار تصمیم شما نیست."
                      : "درخواستی برای نمایش وجود ندارد."}
                </Alert>
              )}
              {data && admin && !cards && data.items.length > 0 ? (
                <AdminTable items={data.items} openDetail={openDetail} />
              ) : (
                data?.items.map((r) => (
                  <RequestCard
                    key={r.id + "-" + r.version}
                    {...props}
                    r={r}
                    detail={!!id}
                    personal={r.mine && !admin}
                  />
                ))
              )}
              {data &&
                data.total > data.page_size &&
                (small ? (
                  <Stack
                    direction="row"
                    justifyContent="center"
                    alignItems="center"
                    gap={1}
                  >
                    <Button disabled={page === 1} onClick={() => go(page - 1)}>
                      قبلی
                    </Button>
                    <Typography>
                      {fa(page)} از {fa(Math.ceil(data.total / data.page_size))}
                    </Typography>
                    <Button disabled={!data.more} onClick={() => go(page + 1)}>
                      بعدی
                    </Button>
                  </Stack>
                ) : admin ? (
                  <TablePagination
                    component="div"
                    count={data.total}
                    page={page - 1}
                    rowsPerPage={data.page_size}
                    rowsPerPageOptions={[data.page_size]}
                    onPageChange={(_, v) => go(v + 1)}
                  />
                ) : (
                  <Pagination
                    sx={{ alignSelf: "center" }}
                    page={page}
                    count={Math.ceil(data.total / data.page_size)}
                    color="primary"
                    siblingCount={0}
                    renderItem={(item) => (
                      <PaginationItem
                        {...item}
                        page={item.page == null ? null : fa(item.page)}
                      />
                    )}
                    onChange={(_, v) => go(v)}
                  />
                ))}
            </>
          )}
        </Stack>
      )}
      {detail && (
        <Dialog open fullWidth maxWidth="sm" onClose={() => openDetail(null)}>
          <DialogTitle>جزئیات درخواست گواهی</DialogTitle>
          <DialogContent>
            <RequestCard
              {...props}
              detail
              r={detail}
              personal={detail.mine && !admin}
            />
          </DialogContent>
          <DialogActions>
            <Button onClick={() => openDetail(null)}>بستن</Button>
          </DialogActions>
        </Dialog>
      )}
      {request && (
        <FormDialog
          {...{ request, people, send, busy }}
          close={() => setRequest(null)}
        />
      )}
      <NoteDialog
        maxLength={1000}
        open={!!decision}
        title={
          decision
            ? actionLabels[decision.k] +
              " · " +
              kinds[decision.r.info.kind] +
              (decision.r.mine ? "" : " · " + decision.r.info.name)
            : ""
        }
        confirmLabel={actionLabels[decision?.k]}
        warning={decision && consequence(decision)}
        hideNote={decision?.k === "withdraw"}
        onRefresh={refreshDecision}
        required={["reject", "return", "request_void", "deny_void"].includes(
          decision?.k,
        )}
        onClose={() => decide(null)}
        onConfirm={confirm}
      />
      <ResultDialog result={result} onClose={() => show(null)} />
    </Box>
  );
}
