import NotificationTemplatesEditor from "../components/NotificationTemplatesEditor";
import { useCallback, useEffect, useState } from "react";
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
      getOptionLabel={(p) => p.label}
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
        <Typography fontWeight={800}>
          گواهی اشتغال به کار و کسر از حقوق
        </Typography>
        <Typography variant="body2" sx={{ mt: 1.5 }}>
          پس از اعلام آمادگی، گواهی را حضوری از منابع انسانی محل کارتان دریافت
          کنید.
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

function RequestDialog({ request, close, send, busy, people }) {
  const fullScreen = useMediaQuery("(max-width:600px)");
  const [eid, choose] = useState(null);
  const initial = request.edit?.info;
  const [error, fail] = useState("");
  const [profile, setProfile] = useState(request.profile);
  const [f, setF] = useState(() =>
    Object.fromEntries(
      Object.keys(empty).map((k) => [k, initial?.[k] ?? empty[k]]),
    ),
  );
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
      await send({ ...f, father: profile.father || f.father }, eid);
    } catch (ex) {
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
          {request.manual && (
            <Person
              people={people}
              value={eid}
              label="انتخاب پرسنل"
              change={(id) => {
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
                    onChange={(e) =>
                      setF({ ...empty, kind: e.target.value, father: f.father })
                    }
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
                  options={{ self: "برای خودم", other: "ضمانت شخص دیگر" }}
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
          disabled={busy || !p?.enabled}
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
      .then((r) => set(r.data))
      .catch((e) => error(errorText(e)));
  }, [sid]);
  if (err) return <Alert severity="error">{err}</Alert>;
  if (!p) return <LinearProgress />;
  const update = (patch) => set({ ...p, ...patch });
  function move(i, d) {
    const a = [...p.steps];
    a.splice(i + d, 0, ...a.splice(i, 1));
    update({ steps: a });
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
      {[
        ...p.steps,
        ...["unit", "hr", "manager", "hq"].filter((k) => !p.steps.includes(k)),
      ].map((k, i) => (
        <Stack direction="row" alignItems="center" key={k}>
          <FormControlLabel
            sx={{ flex: 1 }}
            label={
              stageNames({ site_name: sites.find((x) => x.id === sid)?.name })[
                k
              ]
            }
            control={
              <Switch
                checked={p.steps.includes(k)}
                onChange={(e) =>
                  update({
                    steps: e.target.checked
                      ? [...p.steps, k]
                      : p.steps.filter((x) => x !== k),
                    ...(k === "hq" && !e.target.checked
                      ? { employment: "off", deduction: "off" }
                      : {}),
                  })
                }
              />
            }
          />
          {i < p.steps.length && (
            <>
              <Button disabled={!i} onClick={() => move(i, -1)}>
                بالا
              </Button>
              <Button
                disabled={i === p.steps.length - 1}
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
            در ارجاع اجباری، تأیید دفتر مرکزی طبق ترتیب بالا و صدور نهایی در
            دفتر مرکزی انجام می‌شود. در ارجاع اختیاری، منابع انسانی پس از
            تأییدها مقصد صدور را انتخاب می‌کند.
          </Alert>
        </>
      )}
      <Button disabled={busy} variant="contained" onClick={() => save(p)}>
        ذخیره تنظیمات
      </Button>
    </Stack>
  );
}

function MessageTab({ sid }) {
  const url = api + "/settings/" + sid + "/notification-templates";
  const load = useCallback(async () => (await apiClient.get(url)).data, [url]);
  const save = useCallback(
    async (texts) => (await apiClient.put(url, texts)).data,
    [url],
  );
  return (
    <NotificationTemplatesEditor load={load} save={save} example="{name}" />
  );
}

function stageNames(r) {
  const hr = "منابع انسانی " + (r.site_name || "مبدأ");
  return {
    ...steps,
    hr,
    issue: "صدور توسط " + hr,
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
            ? "در انتظار " +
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
        (names[role] || role) +
        (decision === "reject"
          ? " · رد شد"
          : decision === "return"
            ? " · برگشت برای اصلاح"
            : ""),
      state,
    })),
  };
}
const eventLabel = (e) => labels[e.action] || "به‌روزرسانی درخواست";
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
      {labels[k]}
    </Button>
  );

  return (
    <Card variant="outlined" sx={{ borderRadius: 3 }}>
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
            جهت ارائه به: <b>{i.recipient}</b>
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
              {i.name} ({i.code})
            </Typography>
          )}
          {i.issued && (
            <Typography variant="caption">تاریخ صدور {i.issued}</Typography>
          )}
          {!detail && (
            <Typography
              aria-hidden="true"
              color="text.secondary"
              align="center"
            >
              {showFlow ? "⌃" : "⌄"}
            </Typography>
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
          {!past && r.mine && r.state === "returned" && (
            <Button size="small" variant="contained" onClick={() => edit(r)}>
              اصلاح درخواست
            </Button>
          )}
          {r.can && r.state === "pending" && (
            <>
              {action(issuing ? "issue" : "approve")}
              {action("reject", "outlined", "error")}
              {action("return", "outlined", "warning")}
              {r.refer && action("refer", "outlined")}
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
            r.voidable &&
            action("request_void", "outlined", "warning")}
          {r.can && r.state === "void_pending" && (
            <>
              {action("approve_void", "contained", "error")}
              {action("deny_void", "outlined")}
            </>
          )}
          {r.can && r.state === "transit" && action("receive")}
          {admin && detail && r.redirectable && action("redirect")}
          {r.can &&
            r.state === "issued" &&
            !r.redirectable &&
            action("deliver")}
          {admin &&
            detail &&
            i.kind === "deduction" &&
            !r.redirectable &&
            ["issued", "delivered"].includes(r.state) && (
              <>
                {!r.commitment && action("active")}
                {r.commitment === "active" && action("settled")}
                {(!r.commitment || r.commitment === "active") &&
                  action("void", "outlined", "error")}
              </>
            )}
          {!detail && !own && (
            <Button size="small" onClick={() => openDetail(r)}>
              جزئیات
            </Button>
          )}
        </Stack>
        {admin && detail && !!Object.keys(r.assigned || {}).length && (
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
      <AccordionSummary>جایگزینی مسئول در این درخواست ▾</AccordionSummary>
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
      <Table size="small">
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
                {r.info.name} ({r.info.code})
              </TableCell>
              <TableCell>{r.info.unit || "—"}</TableCell>
              <TableCell>{kinds[r.info.kind]}</TableCell>
              <TableCell sx={{ overflowWrap: "anywhere", maxWidth: 220 }}>
                {r.info.recipient}
              </TableCell>
              <TableCell sx={{ whiteSpace: "nowrap" }}>
                {formatDateTime(r.created)}
              </TableCell>
              <TableCell>
                <LoanStatusChip item={present(r)} />
              </TableCell>

              <TableCell>
                <Button size="small" onClick={() => openDetail(r)}>
                  جزئیات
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
  const mine = !admin && !id && view === "mine";
  const fail = (e) => setError(errorText(e));
  function change(v) {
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
      .then((r) => active && count(r.data))
      .catch(fail);
    return () => {
      active = false;
    };
  }, [admin, revision]);
  useEffect(() => {
    let live = true;
    rows(null);
    if (view === "settings" || view === "notify" || (admin && !sid)) return;
    apiClient
      .get(api, { params: { view, sid: sid || undefined, id, page, q } })
      .then(({ data }) => {
        if (!live) return;
        if (page > 1 && !data.items.length) {
          go(1);
          return;
        }
        rows(data);
      })
      .catch((e) => {
        if (live) fail(e);
      });
    return () => {
      live = false;
    };
  }, [id, view, page, sid, q, revision, admin]);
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
    } finally {
      lock(false);
    }
  }
  const FormDialog = request?.edit ? EditWithGate : RequestDialog;
  const props = {
    admin,
    busy,
    past: view === "past",
    openDetail,
    decide,
    edit: (r) => setRequest({ edit: r }),
  };
  function send(form, eid) {
    const edit = request.edit;
    return write(
      () =>
        edit
          ? apiClient.post(api + "/" + edit.id + "/action", {
              version: edit.version,
              action: "resubmit",
              form,
            })
          : apiClient.post(api, form, { params: { eid: eid || undefined } }),
      "درخواست گواهی ثبت شد.",
      () => change(admin ? "admin" : "mine"),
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
      "عملیات ثبت شد.",
      () => {
        if (id) change(r.mine ? "mine" : "past");
        else if (view === "inbox" && data?.items.length === 1 && page > 1)
          go(page - 1);
      },
    );
  }
  const tabs = admin
    ? [
        ...(s?.manage ? [{ key: "admin", label: "درخواست‌ها و تعهدات" }] : []),
        ...(s?.settings
          ? [
              { key: "settings", label: "تنظیمات" },
              { key: "notify", label: "متن اعلان و اطلاعیه" },
            ]
          : []),
      ]
    : [
        { key: "mine", label: "درخواست‌های من" },
        ...(inbox.count || inbox.history || view !== "mine"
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
    <Box sx={admin ? {} : { maxWidth: 900, mx: "auto" }}>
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
            site(n);
            list([]);
            change(sites.find((x) => x.id === n).manage ? "admin" : "settings");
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
        <Button sx={{ mb: 2 }} onClick={() => change("mine")}>
          بازگشت به درخواست‌ها
        </Button>
      ) : (
        <PillTabs
          tabs={tabs}
          value={view === "past" ? "inbox" : view}
          onChange={change}
        />
      )}
      {error && (
        <Alert severity="error" sx={{ mb: 2 }}>
          {error}
        </Alert>
      )}
      {view === "notify" && s?.settings ? (
        <MessageTab key={sid} sid={sid} />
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
                    ? "در انتظار شما (" + fa(inbox.count) + ")"
                    : "در انتظار شما",
                },
                { key: "past", label: "سوابق اقدام" },
              ]}
              value={view}
              onChange={change}
            />
          )}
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
                sx={{ minWidth: 220 }}
              />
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
          {!data && !error && (!admin || !sites || sid) && <CircularProgress />}
          {data && !data.items.length && (
            <Alert severity="info">
              {mine
                ? "هنوز درخواستی ثبت نشده است."
                : view === "inbox"
                  ? "درخواستی در انتظار تصمیم شما نیست."
                  : "درخواستی برای نمایش وجود ندارد."}
            </Alert>
          )}
          {data && admin && !small && data.items.length > 0 ? (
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
            (admin ? (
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
            ? labels[decision.k] +
              " · " +
              kinds[decision.r.info.kind] +
              (decision.r.mine ? "" : " · " + decision.r.info.name)
            : ""
        }
        confirmLabel={labels[decision?.k]}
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
