import { useEffect, useState } from "react";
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
  useTheme,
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
import { LoanSteps } from "../components/loans/LoanShared";
import PillTabs from "../components/PillTabs";
import AccessGateDialog from "../components/AccessGateDialog";
import { useAccessGateStatus } from "../hooks/useAccessGateStatus";
import ExpandMoreIcon from "@mui/icons-material/ExpandMore";
import BackLink from "../components/BackLink";
import { apiClient } from "../api/client";
const api = "/certificates";
const kinds = {
  employment: "گواهی اشتغال به کار",
  deduction: "گواهی کسر از حقوق",
};
const steps = {
  unit: "سرپرست واحد",
  hr: "منابع انسانی سایت",
  manager: "مدیر سایت",
  hq: "منابع انسانی دفتر مرکزی",
  issue: "صدور در سایت",
  issueHQ: "صدور در دفتر مرکزی",
  delivery: "تحویل حضوری",
};
const labels = {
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
const date = (t) =>
  new Date(t).toLocaleString("fa-IR", { timeZone: "Asia/Tehran" });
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
        gridTemplateColumns: "repeat(auto-fit,minmax(170px,1fr))",
      }}
    >
      {Object.entries({
        پرسنل: i.name,
        "کد پرسنلی": i.code,
        "نام پدر": i.father,
        "کد ملی": i.national,
        "تاریخ استخدام": i.hire,
        واحد: i.unit,
      }).map(([k, v]) => (
        <Typography variant="body2" key={k}>
          {k}‌ ‌ <b>{v || "—"}</b>
        </Typography>
      ))}
    </Box>
  );
}
function Form(props) {
  return props.eid ? (
    <CertificateForm {...props} />
  ) : (
    <GuardedForm {...props} />
  );
}

function GuardedForm(props) {
  const { status, refresh } = useAccessGateStatus();
  const gate = status?.blocked_features?.certificate_request;
  const [open, setOpen] = useState(false);
  useEffect(() => {
    setOpen(Boolean(gate));
  }, [gate]);
  return (
    <>
      <AccessGateDialog
        open={open}
        gate={gate}
        count={
          gate === "pending_evaluations"
            ? status?.pending_evaluations
            : status?.unread_notices
        }
        byPeriod={status?.pending_by_period}
        onClose={() => setOpen(false)}
      />
      {gate ? (
        <Alert
          severity="warning"
          action={<Button onClick={() => setOpen(true)}>مشاهده</Button>}
        >
          ابتدا پیش‌نیاز ثبت درخواست را تکمیل کنید.
        </Alert>
      ) : (
        <CertificateForm
          {...props}
          send={async (f) => {
            const current = await refresh();
            if (!current?.blocked_features?.certificate_request) props.send(f);
          }}
        />
      )}
    </>
  );
}

function CertificateForm({ eid, send, busy, initial }) {
  const [p, setP] = useState(null),
    [f, setF] = useState(() =>
      Object.fromEntries(
        Object.keys(empty).map((k) => [k, initial?.[k] ?? empty[k]]),
      ),
    ),
    [err, setErr] = useState("");
  useEffect(() => {
    let live = true;
    apiClient
      .get(api + "/profile", { params: { eid } })
      .then((r) => live && setP(r.data))
      .catch((e) => live && setErr(errorText(e)));
    return () => {
      live = false;
    };
  }, [eid]);
  if (err) return <Alert severity="error">{err}</Alert>;
  if (!p) return <LinearProgress />;
  if (!p.enabled)
    return <Alert severity="info">ثبت گواهی برای سایت شما فعال نیست.</Alert>;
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
    <Stack
      spacing={2}
      component="form"
      onSubmit={(e) => {
        e.preventDefault();
        send({ ...f, father: p.father || f.father });
      }}
    >
      <Identity info={p} />
      {!p.father && field("father", "نام پدر پرسنل برای این درخواست", 100)}
      {!initial && (
        <Choice
          label="نوع درخواست"
          options={kinds}
          value={f.kind}
          change={(kind) => setF({ ...empty, kind, father: f.father })}
        />
      )}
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
      {field("recipient", bank ? "نام بانک" : "جهت ارائه به", 180)}
      {bank && field("branch", "کد شعبه (اختیاری)", 30, false)}
      {field("reason", "توضیحات درخواست", 1500)}
      <Button variant="contained" type="submit" disabled={busy}>
        {initial ? "ارسال مجدد" : "ثبت درخواست"}
      </Button>
    </Stack>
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
    <Stack spacing={2}>
      <FormControlLabel
        control={
          <Checkbox
            checked={p.enabled}
            onChange={(e) => update({ enabled: e.target.checked })}
          />
        }
        label="فعال‌سازی ثبت درخواست در این سایت"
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
            label={steps[k]}
            control={
              <Checkbox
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
      <Choice
        label="شماره گواهی"
        value={p.numbering}
        options={{ auto: "خودکار", manual: "دستی" }}
        change={(numbering) => update({ numbering })}
      />
      <Accordion>
        <AccordionSummary>
          متن اعلان‌ها و متغیر شماره درخواست {"{id}"} ‌ ▾
        </AccordionSummary>
        <AccordionDetails>
          <Stack spacing={2}>
            {Object.entries(p.messages).map(([k, v]) => (
              <TextField
                key={k}
                multiline
                label={labels[k]}
                value={v}
                inputProps={{ maxLength: 300 }}
                onChange={(e) =>
                  update({ messages: { ...p.messages, [k]: e.target.value } })
                }
              />
            ))}
          </Stack>
        </AccordionDetails>
      </Accordion>
      <Button disabled={busy} variant="contained" onClick={() => save(p)}>
        ذخیره تنظیمات
      </Button>
    </Stack>
  );
}
function Progress({ r }) {
  const theme = useTheme();
  const narrow = useMediaQuery(theme.breakpoints.down("sm"));
  const titles = {
    ...steps,
    submit: "ثبت درخواست",
    approval: "تأیید",
    refer: "ارجاع به دفتر مرکزی",
  };
  const flow = (r.progress || []).map(({ role, state }, idx) => ({
    key: role + idx,
    label: titles[role] || role,
    state,
  }));
  return (
    <Box sx={{ width: "100%", minWidth: 0 }}>
      <LoanSteps
        item={{
          steps: flow,
          status: r.state === "returned" ? "rejected" : r.state,
        }}
        vertical={narrow || flow.length > 6}
      />
    </Box>
  );
}
function Item({ r, people, admin, busy, doAction, open, mine, past }) {
  const [note, setNote] = useState(""),
    [serial, setSerial] = useState(""),
    [old, from] = useState(null),
    [next, to] = useState(null);
  const [choices, setChoices] = useState([]);
  useEffect(() => {
    let live = true;
    const site = r.assigned?.[old]?.site;
    setChoices([]);
    if (site)
      apiClient
        .get(api + "/people/" + site)
        .then((res) => {
          if (live) setChoices(res.data);
        })
        .catch(() => {});
    return () => {
      live = false;
    };
  }, [old, r.assigned]);
  const i = r.info;
  function act(action, form) {
    doAction(r.id, {
      action,
      version: r.version,
      note,
      serial,
      old,
      new: next,
      form,
    });
  }
  const button = (k, color = "primary") => (
    <Button
      color={color}
      variant="outlined"
      disabled={busy}
      onClick={() => act(k)}
    >
      {labels[k]}
    </Button>
  );
  const issuing = ["issue", "issueHQ"].includes(r.step);
  return (
    <Accordion
      defaultExpanded={open}
      disableGutters
      sx={{
        borderRadius: 2,
        overflow: "hidden",
        "&:before": { display: "none" },
        border: 1,
        borderColor: "divider",
      }}
    >
      <AccordionSummary expandIcon={<ExpandMoreIcon />}>
        <Stack width="100%" minWidth={0} gap={1.5}>
          <Stack
            direction="row"
            justifyContent="space-between"
            alignItems="start"
            gap={1}
          >
            <Typography fontWeight="bold">
              {kinds[i.kind]} · {r.id}
            </Typography>
            <Chip
              size="small"
              color={
                r.state === "pending"
                  ? "warning"
                  : r.state === "rejected"
                    ? "error"
                    : "default"
              }
              label={r.state === "pending" ? steps[r.step] : labels[r.state]}
            />
          </Stack>
          <Typography variant="body2">
            {!mine && i.name + " · "}
            {i.recipient} · {date(r.created)}
          </Typography>
          {mine && <Progress r={r} />}
        </Stack>
      </AccordionSummary>
      <AccordionDetails>
        <Stack spacing={2} sx={{ overflowWrap: "anywhere" }}>
          {!mine && <Progress r={r} />}
          <Identity info={i} />
          {i.kind === "deduction" && (
            <Typography>
              {i.guarantee ? "ضمانت " + i.borrower : "برای خود پرسنل"}{" "}
              {i.branch && " · کد شعبه " + i.branch}{" "}
              {r.commitment && " · " + labels[r.commitment]}
            </Typography>
          )}
          {!!r.active && (
            <Alert severity="warning">
              تعداد تعهدات فعال ثبت‌شده در این سایت‌ {r.active}
            </Alert>
          )}
          <Typography sx={{ whiteSpace: "pre-wrap" }}>{i.reason}</Typography>
          {r.serial && (
            <Typography>
              شماره گواهی {r.serial} · تاریخ صدور {i.issued}
            </Typography>
          )}
          {!past && r.mine && r.state === "returned" && (
            <Form initial={i} busy={busy} send={(f) => act("resubmit", f)} />
          )}
          {r.can && r.state === "pending" && (
            <>
              <TextField
                multiline
                size="small"
                label="توضیح اقدام (برای رد یا بازگشت الزامی)"
                value={note}
                onChange={(e) => setNote(e.target.value)}
              />
              {issuing && i.numbering === "manual" && (
                <TextField
                  label="شماره گواهی"
                  size="small"
                  value={serial}
                  onChange={(e) => setSerial(e.target.value)}
                />
              )}
              <Stack direction="row" flexWrap="wrap" gap={1}>
                {button(issuing ? "issue" : "approve", "success")}
                {r.refer && button("refer")}
                {button("return", "warning")}
                {button("reject", "error")}
              </Stack>
            </>
          )}
          {r.can && r.state === "issued" && button("deliver", "success")}
          {admin && i.kind === "deduction" && r.serial && (
            <Stack direction="row" gap={1}>
              {!r.commitment && button("active")}
              {r.commitment === "active" && button("settled")}
              {(!r.commitment || r.commitment === "active") &&
                button("void", "error")}
            </Stack>
          )}
          {admin && !!Object.keys(r.assigned || {}).length && (
            <Accordion>
              <AccordionSummary>انتقال مسئول این درخواست ▾</AccordionSummary>
              <AccordionDetails>
                <Stack spacing={2}>
                  <Choice
                    label="مسئول فعلی یا مرحله بعد"
                    options={Object.fromEntries(
                      Object.entries(r.assigned).map(([id, e]) => [id, e.name]),
                    )}
                    value={old}
                    change={(v) => {
                      to(null);
                      from(Number(v));
                    }}
                  />
                  <Person
                    people={choices}
                    label="جایگزین"
                    value={next}
                    change={to}
                  />
                  {button("transfer")}
                </Stack>
              </AccordionDetails>
            </Accordion>
          )}
          <Divider /> <Typography fontWeight="bold">تاریخچه درخواست</Typography>
          {r.history.map((h, n) => (
            <Typography variant="body2" key={n}>
              {labels[h.action]} · {h.actor} · {date(h.time)}{" "}
              {h.note && " — " + h.note}
            </Typography>
          ))}
        </Stack>
      </AccordionDetails>
    </Accordion>
  );
}
export default function CertificatesPage({ admin = false }) {
  const [params, setParams] = useSearchParams(),
    id = Number(params.get("id")) || undefined;
  const [view, viewAs] = useState(
      admin
        ? "admin"
        : id
          ? "mine"
          : params.get("tab") === "inbox"
            ? "inbox"
            : "new",
    ),
    [sites, setSites] = useState([]),
    [sid, site] = useState(null),
    [people, list] = useState([]),
    [eid, person] = useState(null),
    [inbox, count] = useState({}),
    [data, rows] = useState(null),
    [page, go] = useState(1),
    [query, search] = useState(""),
    [q, filter] = useState(""),
    [msg, show] = useState(null),
    [busy, lock] = useState(false),
    [revision, reload] = useState(0);
  const s = sites.find((x) => x.id === sid);
  const fail = (e) => show({ severity: "error", text: errorText(e) });
  function change(v) {
    viewAs(v);
    go(1);
    rows(null);
    setParams({}, { replace: true });
    filter("");
    search("");
    show(null);
  }
  useEffect(() => {
    if (admin)
      apiClient
        .get(api + "/sites")
        .then(({ data }) => {
          setSites(data);
          const first = data.find((x) => x.manage || x.settings);
          if (first) {
            site(first.id);
            viewAs(first.manage ? "admin" : "settings");
          }
        })
        .catch(fail);
  }, [admin]);
  useEffect(() => {
    let live = true;
    if (sid)
      apiClient
        .get(api + "/people/" + sid)
        .then((r) => live && list(r.data))
        .catch(fail);
    return () => {
      live = false;
    };
  }, [sid]);
  useEffect(() => {
    let active = true;
    if (!admin)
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
    if (
      (id || ["mine", "admin", "past", "inbox"].includes(view)) &&
      (!admin || sid)
    )
      apiClient
        .get(api, {
          params: {
            view: id ? "mine" : view,
            sid: sid || undefined,
            id,
            page,
            q,
          },
        })
        .then((r) => live && rows(r.data))
        .catch((e) => {
          if (live) {
            rows({ items: [] });
            fail(e);
          }
        });
    return () => {
      live = false;
    };
  }, [id, view, page, sid, q, revision, admin]);
  async function write(fn, success, after) {
    if (busy) return;
    lock(true);
    try {
      await fn();
      after?.();
      show({ severity: "success", text: success });
      reload((x) => x + 1);
    } catch (e) {
      fail(e);
    } finally {
      lock(false);
    }
  }
  const tabs = admin
    ? {
        ...(s?.manage
          ? { admin: "درخواست‌ها و تعهدات", new: "ثبت برای پرسنل" }
          : {}),
        ...(s?.settings ? { settings: "تنظیمات" } : {}),
      }
    : {
        new: "ثبت درخواست جدید",
        mine: "درخواست‌های من",
        ...(inbox.count || inbox.history || view === "inbox"
          ? { inbox: "کارتابل تأیید (" + (inbox.count || 0) + ")" }
          : {}),
        ...(inbox.history || view === "past" ? { past: "سوابق اقدام" } : {}),
      };
  return (
    <Stack spacing={2} sx={{ maxWidth: 900, mx: "auto", pb: 5 }}>
      {!admin && <BackLink to="/requests" label="بازگشت به کارتابل درخواست" />}
      <Typography variant="h5" fontWeight={700}>
        {admin ? "مدیریت گواهی‌ها" : "درخواست گواهی"}
      </Typography>
      {admin && (
        <Choice
          label="سایت"
          value={sid}
          options={Object.fromEntries(
            sites
              .filter((x) => x.manage || x.settings)
              .map((x) => [x.id, x.name]),
          )}
          change={(v) => {
            const n = Number(v);
            site(n);
            person(null);
            list([]);
            change(sites.find((x) => x.id === n).manage ? "admin" : "settings");
          }}
        />
      )}
      {id ? (
        <Button onClick={() => change("mine")}>بازگشت به درخواست‌ها</Button>
      ) : (
        tabs[view] && (
          <PillTabs
            tabs={Object.entries(tabs).map(([key, label]) => ({ key, label }))}
            value={view}
            onChange={change}
          />
        )
      )}
      {msg && (
        <Alert
          sx={{ position: "sticky", top: 70, zIndex: 2 }}
          severity={msg.severity}
          onClose={() => show(null)}
        >
          {msg.text}
        </Alert>
      )}
      {!id && view === "settings" && s?.settings && (
        <Card sx={{ p: 2 }}>
          <Settings
            key={sid}
            {...{ sid, people, sites, busy }}
            save={(p) =>
              write(
                () => apiClient.put(api + "/settings/" + sid, p),
                "تنظیمات ذخیره شد.",
              )
            }
          />
        </Card>
      )}
      {!id && view === "new" && (
        <Card sx={{ p: 2 }}>
          <Stack spacing={2}>
            {admin && (
              <Person
                label="انتخاب پرسنل"
                value={eid}
                change={person}
                people={people}
              />
            )}
            {(!admin || eid) && (
              <Form
                key={eid}
                {...{ eid, busy }}
                send={(f) =>
                  write(
                    () =>
                      apiClient.post(api, f, {
                        params: { eid: eid || undefined },
                      }),
                    "درخواست ثبت شد.",
                    () => change(admin ? "admin" : "mine"),
                  )
                }
              />
            )}
          </Stack>
        </Card>
      )}
      {view === "admin" && (
        <Stack direction="row" gap={1}>
          <TextField
            size="small"
            fullWidth
            label="نام، کد پرسنلی یا شماره گواهی"
            value={query}
            onChange={(e) => search(e.target.value)}
          />
          <Button
            onClick={() => {
              go(1);
              filter(query);
            }}
          >
            جست‌وجو
          </Button>
        </Stack>
      )}
      {(id || !["new", "settings"].includes(view)) && !data && (
        <LinearProgress />
      )}
      {data && !data.items.length && (
        <Alert severity="info">درخواستی برای نمایش وجود ندارد.</Alert>
      )}
      {data?.items.map((r) => (
        <Item
          key={r.id + "-" + r.version}
          {...{ r, admin, people, busy }}
          open={!!id}
          mine={r.mine && !admin}
          past={view === "past"}
          doAction={(rid, a) =>
            write(
              () => apiClient.post(api + "/" + rid + "/action", a),
              "عملیات ثبت شد.",
              () => {
                if (
                  !admin &&
                  ["approve", "reject", "return", "deliver", "refer"].includes(
                    a.action,
                  )
                ) {
                  if (id) change("past");
                  else if (view === "inbox") {
                    rows((old) =>
                      old
                        ? {
                            ...old,
                            items: old.items.filter((x) => x.id !== rid),
                          }
                        : old,
                    );
                    if (data?.items.length === 1 && page > 1) go(page - 1);
                  }
                }
              },
            )
          }
        />
      ))}
      {data && (page > 1 || data.more) && (
        <Stack direction="row" justifyContent="center">
          <Button disabled={page === 1} onClick={() => go(page - 1)}>
            قبلی
          </Button>
          {page}
          <Button disabled={!data.more} onClick={() => go(page + 1)}>
            بعدی
          </Button>
        </Stack>
      )}
    </Stack>
  );
}
